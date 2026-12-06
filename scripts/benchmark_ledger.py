#!/usr/bin/env python3
"""Synthetic receipt-scale status benchmark; never reads or changes user data."""
import json,statistics,sys,tempfile,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from tide.app.application import Application
from tide.core.settings import write_json
with tempfile.TemporaryDirectory(prefix='tide-ledger-bench-') as tmp:
 app=Application(tmp);req=app.request({'history':'off','types':['knowledge'],'language':'en'})
 for n in (0,1000,10000):
  write_json(app.feed.path,{'cards':[],'exposures':[], 'deliveries':{str(i):{'scope':'old','result':{'cards':[{'id':str(i),'presentation':'Historical card. '*90}]}} for i in range(n)}})
  times=[];before=app.feed.path.stat().st_mtime_ns
  for _ in range(5):
   start=time.perf_counter();app.feed.status(req);times.append((time.perf_counter()-start)*1000)
  print(json.dumps({'receipts':n,'bytes':app.feed.path.stat().st_size,'medianMs':round(statistics.median(times),2),'firstMs':round(times[0],2),'rewritten':before!=app.feed.path.stat().st_mtime_ns}))
