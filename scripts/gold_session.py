#!/usr/bin/env python3
"""Gate gold collection by New York sessions, including DST and broker overrides.

Regular spot-gold convention: Sunday 18:00 through Friday 17:00 New York,
with a daily 17:00-18:00 break. Exceptional broker holidays need UTC overrides;
this is not a claim that every broker quotes at exactly those boundaries.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from zoneinfo import ZoneInfo


def instant(value):
    value=datetime.fromisoformat(value.replace('Z','+00:00'))
    if value.tzinfo is None:
        raise ValueError('Session timestamps need an explicit timezone')
    return value.astimezone(timezone.utc)


def market_status(at,closures=()):
    now=instant(at)
    local=now.astimezone(ZoneInfo('America/New_York'))
    reason=None
    for item in closures:
        start,end=instant(item['start']),instant(item['end'])
        if end<=start:
            raise ValueError('Broker closure end must follow start')
        if start<=now<end:
            reason='broker closure: '+item.get('reason','configured override')
    day,hour=local.weekday(),local.hour
    if reason is None:
        if day==5 or (day==4 and hour>=17) or (day==6 and hour<18):
            reason='weekend closed'
        elif hour==17:
            reason='daily 17:00-18:00 New York break'
    return {'is_open':reason is None,'utc':now.isoformat(),'new_york':local.isoformat(),
            'reason':reason or 'regular gold session open'}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--at',default=datetime.now(timezone.utc).isoformat())
    p.add_argument('--closures',type=Path,default=Path('config/gold_market_closures.json'))
    p.add_argument('--github-output',type=Path)
    args=p.parse_args()
    closures=json.loads(args.closures.read_text())['closures']
    status=market_status(args.at,closures)
    if args.github_output:
        with args.github_output.open('a') as stream:
            stream.write('is_open='+str(status['is_open']).lower()+'\n')
    print(json.dumps(status,indent=2))
