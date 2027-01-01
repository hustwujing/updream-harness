"""Reference-only catalog. No cross-service tables or implicit runtime DDL."""
import hashlib
import json
import re
import unicodedata


async def migrate(db):
    """Run explicitly with the standalone Reference migration identity."""
    async with db.transaction():
        await db.execute("""
            CREATE TABLE IF NOT EXISTS reference_snapshots(
                id text PRIMARY KEY, revision bigint NOT NULL CHECK(revision >= 0),
                active boolean NOT NULL DEFAULT false, created_at timestamptz NOT NULL DEFAULT now());
            CREATE UNIQUE INDEX IF NOT EXISTS reference_active ON reference_snapshots(active) WHERE active;
            CREATE TABLE IF NOT EXISTS reference_versions(
                item_id text NOT NULL, version bigint NOT NULL CHECK(version>0),
                kind text NOT NULL, entity_id text NOT NULL, title text NOT NULL,
                sha256 text NOT NULL, dependencies text[] NOT NULL, revoked boolean NOT NULL DEFAULT false,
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
            CREATE INDEX IF NOT EXISTS reference_entity ON reference_versions(kind,entity_id);
        """)


def normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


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
    return result


class Catalog:
    def __init__(self, db):
        self.db = db

    async def ready(self):
        return await self.db.fetchval('SELECT EXISTS(SELECT 1 FROM reference_snapshots WHERE active)')

    async def activate(self, snapshot, revision, scope, items, *, permit):
        """One source per configured authority. Call with an importer connection only."""
        if not permit():
            raise ValueError('reference_disabled')
        if scope not in ('all','selected') or not items or not re.fullmatch('[0-9a-f]{64}',snapshot):
            raise ValueError('reference_invalid_snapshot')
        db = self.db
        async with db.transaction():
            await db.execute('SELECT pg_advisory_xact_lock(67540411)')
            base = await db.fetchrow('SELECT id,revision FROM reference_snapshots WHERE active FOR UPDATE')
            if base and base['id']==snapshot:
                return False
            if (not base and scope=='selected') or (base and revision < base['revision']):
                raise ValueError('reference_snapshot_conflict')
            if await db.fetchval('SELECT EXISTS(SELECT 1 FROM reference_snapshots WHERE id=$1)',snapshot):
                raise ValueError('reference_snapshot_conflict')
            await db.execute('INSERT INTO reference_snapshots(id,revision) VALUES($1,$2)',snapshot,revision)
            if scope=='selected':
                await db.execute("""INSERT INTO reference_members
                    SELECT $1,item_id,version FROM reference_members WHERE snapshot_id=$2""",snapshot,base['id'])
            for item in items:
                key,version=item['item_id'],item['version']
                prior=await db.fetchrow("""SELECT version,sha256,revoked FROM reference_versions
                    WHERE item_id=$1 ORDER BY version DESC LIMIT 1""",key)
                if prior and (prior['version']>version or prior['version']==version
                              and (prior['sha256']!=item['sha256'] or prior['revoked'])):
                    raise ValueError('reference_version_conflict')
                if not prior or prior['version']<version:
                    await db.execute("""INSERT INTO reference_versions
                        (item_id,version,kind,entity_id,title,sha256,dependencies)
                        VALUES($1,$2,$3,$4,$5,$6,$7)""",key,version,item['kind'],item['entity_id'],
                        item['title'],item['sha256'],item['dependencies'])
                    values=terms(item['title'],item['aliases'])
                    await db.execute("""INSERT INTO reference_terms(term,weight,item_id,version)
                        SELECT term,weight,$3,$4 FROM unnest($1::text[],$2::smallint[]) AS t(term,weight)""",
                        list(values),list(values.values()),key,version)
                await db.execute("""INSERT INTO reference_members VALUES($1,$2,$3)
                    ON CONFLICT(snapshot_id,item_id) DO UPDATE SET version=excluded.version""",snapshot,key,version)
            if not permit():
                raise ValueError('reference_disabled')
            await db.execute('UPDATE reference_snapshots SET active=false WHERE active')
            await db.execute('UPDATE reference_snapshots SET active=true WHERE id=$1',snapshot)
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
        keys=list(dict.fromkeys([query]+[query[i:i+2] for i in range(len(query)-1)]))
        rows=await self.db.fetch("""WITH matches AS (
            SELECT v.item_id,v.version,v.title,v.kind,sum(t.weight) AS score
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
            ORDER BY score DESC,item_id""",snapshot,keys,types,score,after,limit+1)
        next_cursor=None
        if len(rows)>limit:
            last=rows[limit-1]
            next_cursor=f"{prefix}.{last['score']}.{last['item_id']}"
        return dict(snapshot_id=snapshot, items=[dict(row) for row in rows[:limit]],next_cursor=next_cursor)
