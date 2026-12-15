"""Aggregate private app delivery counters. Does not load any Watson text."""
from collections import Counter
from datetime import datetime, timezone, timedelta
import argparse, json
from pathlib import Path

def report(path, days):
    since=datetime.now(timezone.utc)-timedelta(days=days)
    totals={}
    malformed=0
    if path.exists():
        with path.open() as f:
            for line in f:
                try:
                    r=json.loads(line)
                    if datetime.fromisoformat(r["at"]) < since:
                        continue
                    key=(r['client'],r['version'])
                    group=totals.setdefault(key,dict(outcomes=Counter(),input_chars=0,rendered_chars=0))
                    group['outcomes'][r['outcome']]+=1
                    group['input_chars']+=r['source_chars']
                    group['rendered_chars']+=r['rendered_chars']
                except (KeyError,TypeError,ValueError):
                    malformed+=1
    return dict(days=days,invalid_lines=malformed,clients=[
        dict(client=k[0],version=k[1],**v) for k,v in sorted(totals.items())],
        limitation='Local renders only. Verify actual model outcomes, omissions and unauthorized attempts separately.')

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--days',type=int,default=7)
    print(json.dumps(report(Path(__file__).resolve().parent/'events.jsonl',p.parse_args().days),indent=2))
