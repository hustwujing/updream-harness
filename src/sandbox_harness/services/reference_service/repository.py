"""Reference-only catalog. No cross-service tables or implicit runtime DDL."""
import hashlib
import json
import re
import unicodedata

from .packages import CATALOG_FORMAT,EXPORT_FORMAT


async def migrate(db):
    """Run explicitly with the standalone Reference migration identity."""
    async with db.transaction():
        await db.execute("""
            CREATE TABLE IF NOT EXISTS reference_snapshots(
                id text PRIMARY KEY, revision bigint NOT NULL CHECK(revision >= 0),
                active boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now());
            ALTER TABLE reference_snapshots ADD COLUMN IF NOT EXISTS origin text NOT NULL
                DEFAULT 'updream.material-export/v1';
            CREATE UNIQUE INDEX IF NOT EXISTS reference_active ON reference_snapshots(active) WHERE active;
            CREATE TABLE IF NOT EXISTS reference_revocations(
                source_item_id text PRIMARY KEY, through_version bigint NOT NULL CHECK(through_version>0));
            CREATE TABLE IF NOT EXISTS reference_versions(
                item_id text NOT NULL, version bigint NOT NULL CHECK(version>0),
                source_item_id text NOT NULL, kind text NOT NULL, entity_id text NOT NULL, title text NOT NULL,
                sha256 text NOT NULL, details jsonb NOT NULL, previews jsonb NOT NULL, dependencies text[] NOT NULL, revoked boolean NOT NULL DEFAULT false,
                PRIMARY KEY(item_id,version));
            CREATE TABLE IF NOT EXISTS reference_members(
                snapshot_id text NOT NULL REFERENCES reference_snapshots(id),
                item_id text NOT NULL, version bigint NOT NULL,
                PRIMARY KEY(snapshot_id,item_id), FOREIGN KEY(item_id,version)
                REFERENCES reference_versions(item_id,version));
            CREATE TABLE IF NOT EXISTS reference_terms(
                term text NOT NULL, item_id text NOT NULL, version bigint NOT NULL,
                weight smallint NOT NULL, PRIMARY KEY(term,item_id,version),
                FOREIGN KEY(item_id,version) REFERENCES reference_versions(item_id,version));
            CREATE INDEX IF NOT EXISTS reference_version_source ON reference_versions(source_item_id);
            CREATE INDEX IF NOT EXISTS reference_entity ON reference_versions(kind,entity_id);
        """)


def normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def compact(text):
    # Preserve short symbolic names such as C++ and avoid an empty lookup for punctuation.
    joined = ''.join(ch for ch in text if ch.isalnum())
    return joined if len(joined) >= 2 else text


def bigrams(text):
    return (text[i:i+2] for i in range(len(text)-1))


def compact_terms(names):
    result = {}
    for text, weight in names:
        joined = compact(text)
        if joined == text:
            continue
        result[joined] = max(result.get(joined, 0), weight - 5)
        for pair in bigrams(joined):
            result.setdefault(pair, 2)
    return result


def terms(title, aliases):
    result = {'': 0}
    for text,weight in [(title,100), *((item,80) for item in aliases)]:
        text = normalize(text)
        if not text:
            continue
        result[text] = max(result.get(text,0),weight)
        for i in range(len(text)):
            result.setdefault(text[i],1)
            result.setdefault(text[i:i+2],2)
    names = [(term, weight) for term, weight in result.items() if weight >= 80]
    for term, weight in compact_terms(names).items():
        result.setdefault(term, weight)
    return result


class Catalog:
    def __init__(self, db):
        self.db = db

    async def index_names(self, *, permit):
        """Importer maintenance only. Original title and alias terms remain authoritative."""
        db = self.db
        added = 0
        async with db.transaction():
            await db.execute('SELECT pg_advisory_xact_lock(67540411)')
            if not permit():
                raise ValueError('reference_disabled')
            rows = db.cursor("""SELECT t.item_id,t.version,array_agg(t.term ORDER BY t.term) AS names,
                    array_agg(t.weight ORDER BY t.term) AS weights
                FROM reference_terms t JOIN reference_members m USING(item_id,version)
                JOIN reference_snapshots s ON s.id=m.snapshot_id
                WHERE s.active AND t.weight IN (100,80)
                GROUP BY t.item_id,t.version""", prefetch=64)
            async for row in rows:
                extra = compact_terms(zip(row['names'], row['weights']))
                if extra:
                    added += await db.fetchval("""WITH inserted AS (
                        INSERT INTO reference_terms(term,weight,item_id,version)
                        SELECT term,weight,$3,$4 FROM unnest($1::text[],$2::smallint[]) AS t(term,weight)
                        ON CONFLICT DO NOTHING RETURNING 1)
                        SELECT count(*) FROM inserted""",
                        list(extra),list(extra.values()),row['item_id'],row['version'])
            if not permit():
                raise ValueError('reference_disabled')
        return added

    async def ready(self):
        return await self.db.fetchval('SELECT EXISTS(SELECT 1 FROM reference_snapshots WHERE active)')

    async def revoke(self, source_id, through_version):
        """An operator can withdraw a source before its first delivery, including derived members."""
        if (not re.fullmatch('[a-f0-9]{32}',source_id) or type(through_version) is not int
                or not 0<through_version<2**63):
            raise ValueError('reference_revocation_invalid')
        db=self.db
        async with db.transaction():
            await db.execute('SELECT pg_advisory_xact_lock(67540411)')
            applied=await db.fetchval("""INSERT INTO reference_revocations VALUES($1,$2)
                ON CONFLICT(source_item_id) DO UPDATE SET through_version=excluded.through_version
                WHERE reference_revocations.through_version<excluded.through_version
                RETURNING true""",source_id,through_version)
            if not applied:
                return False
            await db.execute("""UPDATE reference_versions SET revoked=true
                WHERE source_item_id=$1 AND version<=$2 AND NOT revoked""",source_id,through_version)
            base=await db.fetchrow('SELECT id,revision,origin FROM reference_snapshots WHERE active FOR UPDATE')
            if not base or not await db.fetchval("""SELECT EXISTS(SELECT 1 FROM reference_members
                    JOIN reference_versions USING(item_id,version) WHERE snapshot_id=$1 AND revoked)""",base['id']):
                return True
            snapshot=hashlib.sha256(f"withdraw/{base['id']}/{source_id}/{through_version}".encode()).hexdigest()
            await db.execute('INSERT INTO reference_snapshots(id,revision,origin) VALUES($1,$2,$3)',snapshot,base['revision'],base['origin'])
            await db.execute("""INSERT INTO reference_members
                SELECT $1,item_id,version FROM reference_members JOIN reference_versions USING(item_id,version)
                WHERE snapshot_id=$2 AND NOT revoked""",snapshot,base['id'])
            await self._switch(snapshot)
            return True

    async def _switch(self,snapshot):
        await self.db.execute('UPDATE reference_snapshots SET active=false WHERE active')
        await self.db.execute('UPDATE reference_snapshots SET active=true WHERE id=$1',snapshot)

    async def activate(self, snapshot, revision, scope, items, *, permit,origin=EXPORT_FORMAT,base_snapshot=None):
        """One source per configured authority. Call with an importer connection only."""
        if not permit():
            raise ValueError('reference_disabled')
        if scope not in ('all','selected') or not items or not re.fullmatch('[0-9a-f]{64}',snapshot):
            raise ValueError('reference_invalid_snapshot')
        db = self.db
        async with db.transaction():
            await db.execute('SELECT pg_advisory_xact_lock(67540411)')
            base = await db.fetchrow('SELECT id,revision,origin FROM reference_snapshots WHERE active FOR UPDATE')
            if origin not in (CATALOG_FORMAT,EXPORT_FORMAT) or (base and base['origin']!=origin):
                raise ValueError('reference_version_origin')
            if base and base['id']==snapshot:
                return False
            if origin==CATALOG_FORMAT and scope=='selected' and (not base or base['id']!=base_snapshot):
                raise ValueError('reference_base_changed')
            if (not base and scope=='selected') or (base and revision <= base['revision']):
                raise ValueError('reference_snapshot_conflict')
            if await db.fetchval("""SELECT EXISTS(SELECT 1 FROM
                    unnest($1::text[],$2::bigint[]) AS u(source_item_id,version)
                    JOIN reference_revocations USING(source_item_id) WHERE version<=through_version)""",
                    [item['source_item_id'] for item in items],[item['version'] for item in items]):
                raise ValueError('reference_version_revoked')
            if await db.fetchval('SELECT EXISTS(SELECT 1 FROM reference_snapshots WHERE id=$1)',snapshot):
                raise ValueError('reference_snapshot_conflict')
            await db.execute('INSERT INTO reference_snapshots(id,revision,origin) VALUES($1,$2,$3)',snapshot,revision,origin)
            if scope=='selected':
                await db.execute("""INSERT INTO reference_members
                    SELECT $1,item_id,version FROM reference_members WHERE snapshot_id=$2""",snapshot,base['id'])
                await db.execute("""DELETE FROM reference_members m USING reference_versions v
                    WHERE m.snapshot_id=$1 AND m.item_id=v.item_id AND m.version=v.version
                    AND v.source_item_id=ANY($2::text[])""",snapshot,
                    sorted({item['source_item_id'] for item in items}))
            for item in items:
                key,version=item['item_id'],item['version']
                prior=await db.fetchrow("""SELECT version,sha256,revoked FROM reference_versions
                    WHERE item_id=$1 ORDER BY version DESC LIMIT 1""",key)
                if prior and (prior['version']>version or prior['version']==version
                              and (prior['sha256']!=item['sha256'] or prior['revoked'])):
                    raise ValueError('reference_version_conflict')
                if not prior or prior['version']<version:
                    await db.execute("""INSERT INTO reference_versions
                        (item_id,version,kind,entity_id,title,sha256,dependencies,details,source_item_id,previews)
                        VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",key,version,item['kind'],item['entity_id'],
                        item['title'],item['sha256'],item['dependencies'],json.dumps(item['details'],ensure_ascii=False),item['source_item_id'],json.dumps(item['previews']))
                    values=terms(item['title'],item['aliases'])
                    await db.execute("""INSERT INTO reference_terms(term,weight,item_id,version)
                        SELECT term,weight,$3,$4 FROM unnest($1::text[],$2::smallint[]) AS t(term,weight)""",
                        list(values),list(values.values()),key,version)
                await db.execute("""INSERT INTO reference_members VALUES($1,$2,$3)
                    ON CONFLICT(snapshot_id,item_id) DO UPDATE SET version=excluded.version""",snapshot,key,version)
            if not permit():
                raise ValueError('reference_disabled')
            await self._switch(snapshot)
            return True

    async def search(self, *, query, types, limit, owner_id, thread_id, cursor=None):
        if not 1 <= limit <= 20:
            raise ValueError('reference_invalid_limit')
        query=normalize(query)
        snapshot=await self.db.fetchval('SELECT id FROM reference_snapshots WHERE active')
        if not snapshot:
            raise ValueError('reference_catalog_unavailable')
        identity=json.dumps([snapshot,query,sorted(types),owner_id,thread_id],separators=(',',':'))
        prefix=hashlib.sha256(identity.encode()).hexdigest()
        score,after=2**31-1,''
        if cursor:
            match=re.fullmatch(prefix+r'\.(\d{1,9})\.([0-9a-f]{32})',cursor)
            if not match:
                raise ValueError('reference_cursor_stale')
            score,after=int(match[1]),match[2]
        joined=compact(query)
        keys=list(dict.fromkeys([query,joined,*bigrams(joined)]))
        rows=await self.db.fetch("""WITH matches AS (
            SELECT v.item_id,v.version,v.title,v.kind,
                sum(CASE WHEN t.term=$7 OR t.term=$8 THEN t.weight ELSE least(t.weight,2) END) AS score
            FROM reference_terms t JOIN reference_members m USING(item_id,version)
            JOIN reference_versions v USING(item_id,version)
            WHERE m.snapshot_id=$1 AND t.term=ANY($2::text[]) AND NOT v.revoked
              AND v.kind=ANY($3::text[]) AND v.kind<>'shared'
            GROUP BY v.item_id,v.version)
            , page AS (SELECT * FROM matches WHERE score<$4 OR (score=$4 AND item_id>$5)
                ORDER BY score DESC,item_id LIMIT $6)
            SELECT p.*, (SELECT count(*) FROM unnest(v.dependencies) AS dep(id)
                WHERE NOT EXISTS (SELECT 1 FROM reference_versions c
                    JOIN reference_members m USING(item_id,version)
                    WHERE m.snapshot_id=$1 AND NOT c.revoked AND c.kind='character'
                    AND c.entity_id=dep.id)) AS missing_members
            FROM page p JOIN reference_versions v USING(item_id,version)
            ORDER BY score DESC,item_id""",snapshot,keys,types,score,after,limit+1,query,joined)
        if not await self.db.fetchval('SELECT active FROM reference_snapshots WHERE id=$1',snapshot):
            raise ValueError('reference_cursor_stale')
        next_cursor=None
        if len(rows)>limit:
            last=rows[limit-1]
            next_cursor=f"{prefix}.{last['score']}.{last['item_id']}"
        return dict(snapshot_id=snapshot, items=[dict(row) for row in rows[:limit]],next_cursor=next_cursor)

    async def resolve(self, *, snapshot_id, item_id, version):
        row=await self.db.fetchrow("""SELECT v.kind,v.title,v.details-'originals' AS details,
                ARRAY(SELECT c.title FROM unnest(v.dependencies) WITH ORDINALITY AS d(id,position)
                    JOIN reference_versions c ON c.entity_id=d.id
                    JOIN reference_members linked ON linked.item_id=c.item_id AND linked.version=c.version
                    WHERE linked.snapshot_id=m.snapshot_id AND c.kind='character' AND NOT c.revoked
                    ORDER BY d.position LIMIT 32) AS related
            FROM reference_members m
            JOIN reference_snapshots s ON s.id=m.snapshot_id
            JOIN reference_versions v USING(item_id,version)
            WHERE m.snapshot_id=$1 AND m.item_id=$2 AND m.version=$3 AND s.active
              AND NOT v.revoked AND v.kind<>'shared'""",snapshot_id,item_id,version)
        if row is None:
            raise ValueError('reference_cursor_stale')
        details=json.loads(row['details'])
        if row['related']:
            details.setdefault('traits',[]).extend('关联角色 · '+name[:100] for name in row['related'])
        return dict(snapshot_id=snapshot_id,item_id=item_id,version=version,
                    kind=row['kind'],title=row['title'],**details)

    async def export_active(self,snapshot_id,item_id,version):
        return await self.db.fetchval("""SELECT EXISTS(SELECT 1 FROM reference_members m
            JOIN reference_snapshots s ON s.id=m.snapshot_id
            JOIN reference_versions v USING(item_id,version)
            WHERE m.snapshot_id=$1 AND m.item_id=$2 AND m.version=$3
              AND s.active AND NOT v.revoked)""",snapshot_id,item_id,version)

    async def export_source(self, *, snapshot_id, item_id, version, member_id):
        row=await self.db.fetchrow("""SELECT v.sha256, v.details->'media' AS media,
            v.details->'originals'->>($4::text) AS original_ref
            FROM reference_members m JOIN reference_snapshots s ON s.id=m.snapshot_id
            JOIN reference_versions v USING(item_id,version)
            WHERE m.snapshot_id=$1 AND m.item_id=$2 AND m.version=$3 AND s.active
              AND NOT v.revoked AND v.kind<>'shared'""",snapshot_id,item_id,version,member_id)
        if row:
            for member in json.loads(row['media']):
                if member['id']==member_id:
                    if row['original_ref']:
                        member['original_ref']=row['original_ref']
                    return row['sha256'],member
        raise ValueError('reference_cursor_stale')

    async def preview_ref(self, *, snapshot_id,item_id,version,member_id):
        ref=await self.db.fetchval("""SELECT v.previews->>($4::text)
            FROM reference_members m JOIN reference_snapshots s ON s.id=m.snapshot_id
            JOIN reference_versions v USING(item_id,version)
            WHERE m.snapshot_id=$1 AND m.item_id=$2 AND m.version=$3 AND s.active
              AND NOT v.revoked AND v.kind<>'shared'""",snapshot_id,item_id,version,member_id)
        if not ref:
            raise ValueError('reference_cursor_stale')
        return ref
