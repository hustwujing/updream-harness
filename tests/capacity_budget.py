"""Compute one pool or cluster resource at a time from an explicit scenario inventory."""
import json
from pathlib import Path
import sys

SCENARIOS = ('normal', 'rollout', 'failure', 'recovery')


def integer(n, minimum=0):
    if type(n) is not int or n < minimum:
        raise ValueError('invalid capacity quantity')
    return n


def evaluate(config):
    if set(config) != {'limit', 'reserved', 'consumers'} or not config['consumers']:
        raise ValueError('incomplete capacity inventory')
    available = integer(config['limit'], 1) - integer(config['reserved'])
    totals = dict.fromkeys(SCENARIOS, 0)
    for consumer in config['consumers']:
        if set(consumer) != {'service','processes','pools','size','overflow','replicas'}:
            raise ValueError('incomplete consumer')
        if not consumer['service'] or set(consumer['replicas']) != set(SCENARIOS):
            raise ValueError('missing service or scenario')
        per_process = integer(consumer['pools'], 1) * (
            integer(consumer['size'], 1) + integer(consumer['overflow']))
        for name in totals:
            totals[name] += per_process * integer(consumer['processes'], 1) * integer(consumer['replicas'][name])
    return {name:available-total for name,total in totals.items()}


if __name__ == '__main__':
    margins = evaluate(json.loads(Path(sys.argv[1]).read_text()))
    print('remaining capacity', margins)
    sys.exit(int(min(margins.values()) < 0))
