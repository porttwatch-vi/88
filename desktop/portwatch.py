import os, sys, json, time, hashlib, re, threading, queue, urllib.request, pathlib, winreg, ctypes
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import filedialog, messagebox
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
root=tk.Tk();root.title('Port Watch VI');root.geometry('760x480');root.configure(bg='#21182e')
status=tk.StringVar(value='Ready');foldervar=tk.StringVar(value=cfg.get('folder','Choose download folder'))
def choose():
    path=filedialog.askdirectory()
    if path:
        if path!=cfg.get('folder'):cfg['last']={}
        cfg['folder']=path;cfg['auto']=True;save('settings.json',cfg);foldervar.set(path);wake.set()
def startup():
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as k:
            winreg.SetValueEx(k,'PortWatchVI',0,winreg.REG_SZ,'"'+sys.executable+'" --tray')
        messagebox.showinfo('Port Watch VI','Startup enabled. Keep the EXE in its current location.')
    except Exception as e:messagebox.showerror('Startup',str(e))
def disable():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run',0,winreg.KEY_SET_VALUE) as k:winreg.DeleteValue(k,'PortWatchVI')
    except FileNotFoundError:pass
tk.Label(root,text='PORT WATCH VI',font=('Segoe UI',24,'bold'),fg='#ff9ed0',bg='#21182e').pack(pady=12)
tk.Label(root,textvariable=foldervar,fg='white',bg='#21182e').pack()
for label,fn in [('Choose folder & enable auto-download',choose),('Enable Windows startup',startup),('Disable Windows startup',disable),('Scan now',wake.set)]:
    tk.Button(root,text=label,command=fn).pack(pady=3)
tk.Label(root,textvariable=status,fg='#71e5b6',bg='#21182e').pack()
log=tk.Text(root,bg='#100d19',fg='white',height=10);log.pack(fill='both',expand=True,padx=12,pady=10)
def poll():
    while not q.empty():
        kind,msg=q.get()
        if kind=='status':status.set(msg)
        else:
            log.insert('end',msg+'\n');log.see('end')
            if kind=='done':
                try:tray.notify(msg,'Download complete')
                except Exception:pass
    root.after(250,poll)
def show():root.deiconify();root.lift()
def quit_app():stop.set();wake.set();tray.stop();root.destroy()
im=Image.new('RGB',(64,64),'#21182e');d=ImageDraw.Draw(im);d.text((16,23),'VI',fill='#ff9ed0')
tray=pystray.Icon('PortWatchVI',im,'Port Watch VI',pystray.Menu(pystray.MenuItem('Open',lambda:root.after(0,show),default=True),pystray.MenuItem('Scan now',lambda:wake.set()),pystray.MenuItem('Exit',lambda:root.after(0,quit_app))))
root.protocol('WM_DELETE_WINDOW',root.withdraw)
tray.run_detached()
if '--tray' in sys.argv and cfg.get('folder'):root.withdraw()
threading.Thread(target=worker,daemon=True).start()
root.after(250,poll);root.mainloop()
