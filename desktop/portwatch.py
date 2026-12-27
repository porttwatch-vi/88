import os, sys, json, time, hashlib, re, threading, queue, urllib.request, pathlib, winreg, ctypes
from concurrent.futures import ThreadPoolExecutor
import webview, http.server, socketserver, datetime, copy, webbrowser
import pystray
from PIL import Image, ImageDraw

BASE=pathlib.Path(os.environ['LOCALAPPDATA'])/'PortWatchVI'
BASE.mkdir(exist_ok=True)
mutex=ctypes.windll.kernel32.CreateMutexW(None,False,'Local\\PortWatchVI')
if ctypes.windll.kernel32.GetLastError()==183: sys.exit()
SOURCES={'Tequila':'https://api.github.com/repos/recompdev/tequila','Mandy':'https://git.getmandy.ch/api/v1/repos/Mandy/Mandy','Darner':'https://git.gtahub.st/api/v1/repos/TrustNo1/Darner','Larp More Better':'https://api.github.com/repos/larp-more-better/larp-more-better','Anachronic':'https://git.gtahub.st/api/v1/repos/LITH/anachronic','Vodka Continued':'https://git.gtahub.st/api/v1/repos/ClemEsBot1/vodka-continued','Suspect':'https://api.github.com/repos/DKSus17/Suspect'}
def read(name,default):
    try:return json.loads((BASE/name).read_text())
    except Exception:return default
def save(name,obj):
    p=BASE/name; tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(obj,indent=2));tmp.replace(p)
cfg=read('settings.json',{})
state=read('downloads.json',{})
q=queue.Queue(); wake=threading.Event(); stop=threading.Event()
snapshot=read('snapshot.json',{'ports':{},'events':[]}); window=None; tray=None
bundle=pathlib.Path(getattr(sys,'_MEIPASS',pathlib.Path(__file__).resolve().parent.parent))
def request(url):
    if not url.startswith('https://'):raise ValueError('HTTPS required')
    return urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'PortWatchVI/1.0'}),timeout=30)
def safe(s):
    clean=re.sub(r'[^a-zA-Z0-9._ -]','_',str(s)).strip(' .')[:100] or 'file'
    return clean+'_'+hashlib.sha256(str(s).encode()).hexdigest()[:8]
def filename(s):
    p=pathlib.PureWindowsPath(str(s));return safe(p.stem)+re.sub(r'[^a-zA-Z0-9.]','',p.suffix)[:15]
def scan(item):
    name,url=item
    try:
        with request(url+'/releases?per_page=100') as f: releases=json.load(f)
        if not isinstance(releases,list):raise ValueError('Invalid release response')
        releases=[r for r in releases if not r.get('draft')]
        releases.sort(key=lambda r:r.get('published_at') or r.get('created_at') or '',reverse=True)
        return name,releases,None
    except Exception as e:return name,[],str(e)
def download(name,r,a,folder):
    tag=r['tag_name']; key=json.dumps([folder,name,tag,a['name']])
    signature=[a.get(k) for k in ('id','size','digest','updated_at','browser_download_url')]
    prior=state.get(key,{})
    if prior.get('signature')==signature and pathlib.Path(prior['path']).is_file():return False
    dest=pathlib.Path(folder)/name/safe(tag);dest.mkdir(parents=True,exist_ok=True)
    target=dest/filename(a['name'])
    if target.exists():target=dest/(str(time.time_ns())+'_'+target.name)
    temp=target.with_suffix(target.suffix+'.part')
    try:
        digest=hashlib.sha256();count=0
        with request(a['browser_download_url']) as f,temp.open('wb') as out:
            while True:
                chunk=f.read(1024*1024)
                if not chunk:break
                out.write(chunk);digest.update(chunk);count+=len(chunk)
        if isinstance(a.get('size'),int) and count!=a['size']:raise ValueError('Size mismatch')
        expected=a.get('digest') or ''
        if expected.startswith('sha256:') and digest.hexdigest()!=expected[7:]:raise ValueError('Checksum mismatch')
        temp.replace(target);state[key]={'signature':signature,'path':str(target)};save('downloads.json',state)
        q.put(('done',name+' / '+tag+' / '+a['name']));return True
    finally:
        temp.unlink(missing_ok=True)
def worker():
    while not stop.is_set():
        wake.clear();folder=cfg.get('folder');q.put(('status','Scanning all seven ports...'))
        with ThreadPoolExecutor(max_workers=7) as pool:
            results=list(pool.map(scan,SOURCES.items()))
        publish(results)
        for name,releases,error in results:
            if error:q.put(('log',name+': '+error));continue
            q.put(('log',name+': '+(releases[0]['tag_name'] if releases else 'No releases')))
            if not folder or not cfg.get('auto',False):continue
            # Latest on first run; subsequently catch up on releases newer than last successful scan.
            since=cfg.get('last',{}).get(name,'')
            selected=[r for r in releases if (r.get('published_at') or r.get('created_at') or '')>=since] if since else releases[:1]
            ok=True
            for r in selected:
                for a in r.get('assets',[]):
                    if stop.is_set():return
                    try:download(name,r,a,folder)
                    except Exception as e:ok=False;q.put(('log',name+' download failed: '+str(e)))
            if ok and releases:
                cfg.setdefault('last',{})[name]=releases[0].get('published_at') or releases[0].get('created_at') or ''
                save('settings.json',cfg)
        q.put(('status','Scan finished. Next scan in 5 minutes.'))
        # Wall clock detects sleep/resume without relying on a suspended timer.
        end=time.time()+300
        while not stop.is_set() and time.time()<end:
            if wake.wait(min(2,max(0,end-time.time()))):break

def publish(results):
    global snapshot
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    old=snapshot; ports={}; events=[]
    for name,releases,error in results:
        prev=old.get('ports',{}).get(name,{})
        url=SOURCES[name].replace('https://api.github.com/repos/','https://github.com/').replace('/api/v1/repos/','/')+'/releases'
        if error:
            ports[name]=dict(prev,url=url,status='error: '+error)
            if prev.get('status')!=ports[name]['status']:events.append(dict(port=name,text='Source connection failed',time=now))
            continue
        rs=[dict(tag=r['tag_name'],date=r.get('published_at') or r.get('created_at'),notes=r.get('body') or '',assets=[a['name'] for a in r.get('assets',[])],files=[dict(name=a['name'],size=a.get('size'),url=a.get('browser_download_url'),id=a.get('id'),digest=a.get('digest'),updated=a.get('updated_at')) for a in r.get('assets',[])]) for r in releases]
        before={r['tag']:r for r in prev.get('releases',[])}; after={r['tag']:r for r in rs}
        if prev.get('baseline'):
            for tag in after.keys()-before.keys():events.append(dict(port=name,text='New release '+tag,time=now))
            for tag in before.keys()-after.keys():events.append(dict(port=name,text='Release no longer listed: '+tag,time=now))
            for tag in before.keys()&after.keys():
                a,b=before[tag],after[tag]
                if a!=b:events.append(dict(port=name,text=('File changed ' if a['files']!=b['files'] else 'Edited release ')+tag,time=now))
        ports[name]=dict(url=url,status='ok',releases=rs,baseline=True)
    ranking=old.get('ranking',{})
    try:
        with request('https://porttwatch-vi.github.io/88/data.json') as f:ranking=json.load(f).get('ranking',ranking)
    except Exception:ranking=dict(ranking,status='unavailable')
    snapshot=dict(checked=now,ports=ports,events=(events+old.get('events',[]))[:500],ranking=ranking)
    save('snapshot.json',snapshot)

class API:
    def settings(self):return {'folder':cfg.get('folder',''), 'auto':cfg.get('auto',False)}
    def choose(self):
        paths=window.create_file_dialog(webview.FOLDER_DIALOG)
        if paths:
            path=str(paths[0])
            if path!=cfg.get('folder'):cfg['last']={}
            cfg['folder']=path;cfg['auto']=True;save('settings.json',cfg);wake.set()
        return self.settings()
    def toggle(self,on):
        cfg['auto']=bool(on);save('settings.json',cfg);wake.set();return self.settings()
    def startup(self,on):
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as k:
            if on:winreg.SetValueEx(k,'PortWatchVI',0,winreg.REG_SZ,'"'+sys.executable+'" --tray')
            else:
                try:winreg.DeleteValue(k,'PortWatchVI')
                except FileNotFoundError:pass
        return 'Windows startup '+('enabled' if on else 'disabled')
    def scan(self):wake.set()
    def open_url(self,url):
        if url.startswith('https://'):webbrowser.open(url)
    def logs(self):
        result=[]
        while not q.empty():
            kind,msg=q.get();result.append(msg)
            if kind=='done':
                try:tray.notify(msg,'Download complete')
                except Exception:pass
        return result

EXTRA="""<script>
window.addEventListener('pywebviewready',async()=>{
 const api=window.pywebview.api, hero=document.querySelector('.hero');
 const panel=document.createElement('section');panel.className='panel';panel.style.padding='16px';panel.hidden=true;
 hero.after(panel);
 const button=(label,fn,parent=panel)=>{let b=document.createElement('button');b.textContent=label;b.onclick=fn;parent.append(b);return b};
 button('Desktop settings',()=>panel.hidden=!panel.hidden,hero);
 let title=document.createElement('h2');title.textContent='Desktop downloads';panel.append(title);
 let info=document.createElement('p');panel.append(info);
 let update=async()=>{let s=await api.settings();info.textContent=(s.folder||'Choose a download folder')+' · Auto-download '+(s.auto?'ON':'OFF')};
 button('Choose folder',async()=>{await api.choose();update()});
 button('Toggle auto-download',async()=>{let s=await api.settings();await api.toggle(!s.auto);update()});
 button('Enable Windows startup',async()=>alert(await api.startup(true)));
 button('Disable Windows startup',async()=>alert(await api.startup(false)));
 let log=document.createElement('pre');log.style.maxHeight='160px';panel.append(log);
 setInterval(async()=>{let lines=await api.logs();if(lines.length)log.textContent=(log.textContent+'\\n'+lines.join('\\n')).slice(-12000)},1000);
 document.getElementById('refresh').addEventListener('click',()=>api.scan());
 document.addEventListener('click',e=>{let a=e.target.closest('a');if(a&&a.href.startsWith('https://')){e.preventDefault();api.open_url(a.href)}});
 update();
});
</script>"""
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path=self.path.split('?')[0]
        if path=='/data.json':body=json.dumps(snapshot).encode();kind='application/json'
        elif path in ('/','/index.html'):body=(bundle/'index.html').read_text(encoding='utf-8').replace('</body>',EXTRA+'</body>').encode();kind='text/html; charset=utf-8'
        else:self.send_error(404);return
        self.send_response(200);self.send_header('Content-Type',kind);self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(body)
    def log_message(self,*args):pass
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
window=webview.create_window('Port Watch VI','http://127.0.0.1:'+str(server.server_port)+'/',js_api=API(),width=1400,height=850,hidden='--tray' in sys.argv and bool(cfg.get('folder')))
exiting=False
def closing():
    if not exiting:window.hide();return False
def quit_app():
    global exiting
    exiting=True;stop.set();wake.set();tray.stop();window.destroy()
window.events.closing+=closing
im=Image.new('RGB',(64,64),'#21182e');d=ImageDraw.Draw(im);d.text((16,23),'VI',fill='#ff9ed0')
tray=pystray.Icon('PortWatchVI',im,'Port Watch VI',pystray.Menu(pystray.MenuItem('Open',lambda:window.show(),default=True),pystray.MenuItem('Scan now',lambda:wake.set()),pystray.MenuItem('Exit',quit_app)))
def background():
    threading.Thread(target=tray.run,daemon=True).start()
    threading.Thread(target=worker,daemon=True).start()
webview.start(background,gui='edgechromium')
