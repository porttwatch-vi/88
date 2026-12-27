import json, os, urllib.request, urllib.error, datetime, pathlib, difflib
from concurrent.futures import ThreadPoolExecutor
P=pathlib.Path('data.json')
sources=[
('Tequila','https://github.com/recompdev/tequila','github'),
('Mandy','https://git.getmandy.ch/Mandy/Mandy','forge'),
('Darner','https://git.gtahub.st/TrustNo1/Darner','forge'),
('Larp More Better','https://github.com/larp-more-better/larp-more-better','github'),
('Anachronic','https://git.gtahub.st/LITH/anachronic','forge'),
('Vodka Continued','https://git.gtahub.st/ClemEsBot1/vodka-continued','forge'),
('Suspect','https://github.com/DKSus17/Suspect','github')]
def get(url, token=False):
 h={'User-Agent':'PortWatch','Accept':'application/json'}
 if token and os.getenv('GH_TOKEN'): h['Authorization']='Bearer '+os.environ['GH_TOKEN']
 with urllib.request.urlopen(urllib.request.Request(url,headers=h),timeout=20) as f: return json.load(f)
def scan(s):
 name,url,kind=s
 try:
  host,repo=url.split('://')[1].split('/',1)
  api='https://api.github.com/repos/'+repo if kind=='github' else 'https://'+host+'/api/v1/repos/'+repo
  try: d=get(api+'/releases?per_page=100',kind=='github')
  except urllib.error.HTTPError as e:
   if e.code==404:
    try: get(api,kind=='github')
    except urllib.error.HTTPError as f:
     if f.code==404:return None,'not found'
    return None,'release API unavailable'
   raise
  if not isinstance(d,list): raise ValueError('Unexpected release response')
  return [{'tag':x['tag_name'],'notes':x.get('body') or '', 'assets':[a['name'] for a in x.get('assets',[])], 'files':[{'name':a['name'],'size':a.get('size'),'url':a.get('browser_download_url'),'id':a.get('id'),'digest':a.get('digest'),'updated':a.get('updated_at')} for a in x.get('assets',[])], 'date':x.get('published_at') or x.get('created_at')} for x in d if not x.get('draft')], 'ok'
 except Exception as e:return None,'error: '+str(e)
old=json.loads(P.read_text()) if P.exists() else {}
now=datetime.datetime.now(datetime.timezone.utc).isoformat()
events=[]
ports={}
with ThreadPoolExecutor(max_workers=8) as pool:
 for (name,url,kind),(releases,status) in zip(sources,pool.map(scan,sources)):
  prev=old.get('ports',{}).get(name,{})
  before=prev.get('releases',[])
  misses=prev.get('misses',0)+1 if status=='not found' else 0
  if misses>=3:status='possibly removed'
  archive=prev.get('archive',[])
  if releases is not None:
   a={x['tag']:x for x in before}; b={x['tag']:x for x in releases}
   if prev.get('baseline'):
    for tag in b.keys()-a.keys():events.append({'port':name,'text':'New release '+tag,'time':now})
    for tag in a.keys()-b.keys():
     archive.append(dict(a[tag],archived_at=now))
     events.append({'port':name,'text':'Release no longer listed: '+tag,'time':now})
    for tag in a.keys()&b.keys():
     x,y=a[tag],b[tag]
     if any(x.get(k)!=y.get(k) for k in ('notes','assets','date')):events.append({'port':name,'text':'Edited release '+tag,'time':now})
     for file in set(x.get('assets',[]))-set(y.get('assets',[])):events.append({'port':name,'text':'Removed file '+tag+': '+file,'time':now})
     xf={f['name']:f for f in x.get('files',[])}
     yf={f['name']:f for f in y.get('files',[])}
     for file in xf.keys()&yf.keys():
      if any(xf[file].get(k)!=yf[file].get(k) for k in ('id','size','digest','updated')):events.append({'port':name,'text':'File replaced or changed '+tag+': '+file,'time':now})
     if x.get('files') is not None and x!=y:archive.append(dict(x,archived_at=now,revision=True))
  if status=='possibly removed' and prev.get('status')!=status:events.append({'port':name,'text':status,'time':now})
  if status!='ok' and status!=prev.get('status'):events.append({'port':name,'text':'Source connection failed: '+status,'time':now})
  ports[name]={'url':url+'/releases','status':status,'misses':misses,'archive':archive,'releases':releases if releases is not None else before,'baseline':releases is not None or prev.get('baseline',False)}
ranking=old.get('ranking',{})
try:
 c=get('https://portwatch-vi.xyz/data/community.json')
 t=get('https://portwatch-vi.xyz/data/tracker.json')
 nuked={n.get('lab') for n in t.get('nukedBuilds',[])}
 rows=[]
 for id,b in c['builds'].items():
  if id in nuked or b.get('status','testing')!='testing':continue
  views=[]
  for mode in ('on','off'):
   m=b.get('modes',{}).get(mode,{})
   testers=m.get('testers',b.get('testers',0) if b.get('rt')==mode else 0)
   v=b if b.get('rt')==mode else m
   lab=v.get('lab',{})
   score=lab.get('score',v.get('score'))
   if not isinstance(score,(int,float)) or testers<25:continue
   g=v.get('gta',{})
   if lab.get('playable',score>=30) and any(not(any(isinstance(g.get(k),(int,float)) for k in fields) or v.get('need',{}).get(part)==0) for part,fields in [('perf',['fps']),('render',['render']),('memory',['vramGb','ramGb'])]):continue
   views.append(dict(name=b.get('name',id),score=score,testers=testers,fps=g.get('fps',v.get('fps')),rt=mode,render=g.get('render'),vramGb=g.get('vramGb'),ramGb=g.get('ramGb'),playable=lab.get('playable'),milestones={k:lab.get(k) for k in ('exeRuns','firstFrame','mainMenu','inWorld','playable') if isinstance(lab.get(k),bool)}))
  if views:rows.append(max(views,key=lambda x:(x['score'],x['testers'])))
 def norm(n):return ''.join(c for c in n.lower() if c.isascii() and c.isalnum())
 def ranks(items):
  tracked={norm(n) for n,_,_ in sources}
  return {norm(b['name']):i+1 for i,b in enumerate(sorted((b for b in items if norm(b['name']) in tracked),key=lambda b:-b['score']))}
 rows=sorted(rows,key=lambda x:(-x['score'],-x['testers']))
 prior=ranks(ranking.get('rows',[]))
 current=ranks(rows)
 previous=prior if prior and prior!=current else ranking.get('previousRanks',{})
 ranking=dict(rows=rows,previousRanks=previous,updated=c.get('updated'),checked=now,status='ok')
except Exception as e:
 ranking=dict(ranking,status='unavailable',attempted=now)
P.write_text(json.dumps({'checked':now,'ranking':ranking,'ports':ports,'events':(events+[e for e in old.get('events',[]) if e.get('port') in ports])[:500]},indent=2))
if events and os.getenv('DISCORD_WEBHOOK'):
 try:
  payload=json.dumps({'content':'Port Watch\\n'+'\\n'.join(e['port']+': '+e['text'] for e in events)[:1800]}).encode()
  urllib.request.urlopen(urllib.request.Request(os.environ['DISCORD_WEBHOOK'],data=payload,headers={'Content-Type':'application/json','User-Agent':'PortWatch'}),timeout=15)
 except Exception as e: print('Discord delivery failed:',type(e).__name__)
