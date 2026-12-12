import asyncio,time,json,urllib.request,resource
from pathlib import Path
import argparse,urllib.parse
p=argparse.ArgumentParser(description='Short real HTTP/SSE connection profiles; run against an explicit disposable deployment.')
p.add_argument('--base',required=True);p.add_argument('--operations',required=True);p.add_argument('--parking',required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
import base64
base=urllib.parse.urlsplit(a.base);host=base.hostname;port=base.port or 80
if base.scheme!='http':raise ValueError('This local load tool requires HTTP; production TLS termination is a separate profile')
PATH='/api/v1/parkings/~'+base64.urlsafe_b64encode(a.parking.encode()).decode().rstrip('=')+'/availability/stream'
async def request(port,path=PATH):
 r,w=await asyncio.open_connection(host,port)
 w.write(f'GET {path} HTTP/1.1\r\nHost: localhost\r\nAccept: text/event-stream\r\n\r\n'.encode());await w.drain()
 return r,w
async def profile(n):
 start=time.monotonic();connections=[];codes={};ready=[];closed=0
 async def connect(i):
  nonlocal closed
  try:
   r,w=await request(port);line=await asyncio.wait_for(r.readline(),5);code=line.decode().split()[1];codes[code]=codes.get(code,0)+1
   if code!='200':w.close();return
   while await r.readline()!=b'\r\n':pass
   # Raw response is chunked. A state frame marker proves a flushed body.
   content=b''
   while b'event: snapshot' not in content:
    content+=await asyncio.wait_for(r.read(16384),10)
    if len(content)>8389632:raise ValueError('frame size')
   ready.append(time.monotonic()-start);connections.append((r,w))
  except Exception as e:codes[type(e).__name__]=codes.get(type(e).__name__,0)+1
 # Bounded batches avoid measuring only a client-side accept burst.
 for offset in range(0,n,100):await asyncio.gather(*(connect(i) for i in range(offset,min(n,offset+100))))
 before=json.load(urllib.request.urlopen(a.operations.rstrip('/')+'/operations/status',timeout=5))
 # One client deliberately stops reading; all remaining clients consume bodies.
 async def read(r):
  try:
   while await r.read(65536):pass
  except Exception:pass
 tasks=[asyncio.create_task(read(r)) for r,w in connections[1:]]
 await asyncio.sleep(10)
 after=json.load(urllib.request.urlopen(a.operations.rstrip('/')+'/operations/status',timeout=5))
 result={'requested':n,'http':codes,'connected':len(connections),'connect_max_seconds':max(ready,default=0),'elapsed_seconds':time.monotonic()-start,'rss_before':before['process']['rss_bytes'],'rss_after':after['process']['rss_bytes'],'cpu_before':before['process']['cpu_seconds'],'cpu_after':after['process']['cpu_seconds'],'outbox_before':before['database']['outbox']['rows'],'outbox_after':after['database']['outbox']['rows'],'active_after':after['runtime']['sse_clients']}
 for r,w in connections:w.close()
 await asyncio.gather(*(w.wait_closed() for r,w in connections),return_exceptions=True)
 for task in tasks:task.cancel()
 await asyncio.gather(*tasks,return_exceptions=True);await asyncio.sleep(1)
 return result
async def main():
 results=[]
 for n in [20,500,2000]:results.append(await profile(n));a.output.write_text(json.dumps(results,indent=2));print(json.dumps(results[-1]),flush=True)
asyncio.run(main())
