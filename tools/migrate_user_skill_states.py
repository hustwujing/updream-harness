#!/usr/bin/env python3
"""Apply the Core private-Skill DISABLED-state constraint migration."""
import argparse,asyncio

from sandbox_harness.common.db.user_skill_state_migration import migrate_user_skill_states


def main()->None:
    parser=argparse.ArgumentParser()
    parser.add_argument("--database-url",required=True)
    args=parser.parse_args()
    changed=asyncio.run(migrate_user_skill_states(args.database_url))
    print("user_skill_state_migrated" if changed else "user_skill_state_already_current")


if __name__=="__main__":main()
