import os, re, sys, tempfile, subprocess, threading, fcntl, time, json, select
import socket, ipaddress, hashlib, contextlib, shutil
from pathlib import Path
from urllib.parse import urlsplit, urljoin
import requests
from flask import Flask
from dotenv import load_dotenv

LIMIT = 45_000_000
DIRECT = set('mp4 mov webm mkv avi m4v jpg jpeg png gif webp pdf zip rar 7z gz txt csv docx xlsx pptx epub'.split())

def classify(url):
    try:
        u = urlsplit(url)
        if (len(url)>4096 or re.search(r'[\s\\\x00-\x1f]',url) or u.scheme!='https'
            or not u.hostname or u.netloc.lower()!=u.hostname or '.' not in u.hostname):
            return None
        ext = Path(u.path).suffix.lower()[1:]
        return ext if ext in DIRECT else 'social'
    except ValueError:
        return None

class Problem(Exception):
    pass

def protect():
    # Only in the separate downloader, including redirect and CDN connections.
    resolve = socket.getaddrinfo
    def public(ip):
        a = ipaddress.ip_address(ip.split('%')[0])
        if getattr(a,'ipv4_mapped',None):
            a = a.ipv4_mapped
        if not a.is_global or a.is_multicast or a.is_reserved or a.is_link_local:
            raise OSError('non-public address')
    def safe(*args,**kwargs):
        entries = resolve(*args,**kwargs)
        for item in entries:
            public(item[4][0])
        return entries
    socket.getaddrinfo = safe
    def audit(event,args):
        if event=='socket.connect':
            addr=args[1]
            if not isinstance(addr,tuple) or addr[1] not in (80,443):
                raise OSError('port denied')
            try:
                public(addr[0])
            except ValueError:
                raise OSError('unresolved address')
        elif event=='subprocess.Popen' and not (FF and args[0]==FF and '-format_whitelist' in args[1]):
            raise OSError('external tools disabled')
    sys.addaudithook(audit)

def direct(url, ext, folder):
    path=Path(folder)/('file.'+ext)
    with requests.get(url,stream=True,timeout=(6,16)) as r:
        r.raise_for_status()
        if r.headers.get('Content-Type','').lower().startswith('text/html'):
            raise Problem('لینک به صفحهٔ وب رسید. لینک مستقیم فایل رو بفرست.')
        if int(r.headers.get('Content-Length') or 0)>LIMIT:
            raise Problem('حجم فایل بالای ۴۵ مگابایته.')
        with path.open('wb') as out:
            for chunk in r.iter_content(131072):
                if out.tell()+len(chunk)>LIMIT:
                    raise Problem('حجم فایل بالای ۴۵ مگابایته.')
                out.write(chunk)
    return path

def pin_url(url):
    for _ in range(6):
        host=urlsplit(url).hostname or ''
        if not classify(url) or not (host in ('pin.it','pinterest.com') or host.endswith('.pinterest.com')):
            raise Problem('لینک اصلی پین رو بفرست.')
        if '/pin/' in urlsplit(url).path:
            return url
        with requests.get(url,allow_redirects=False,stream=True,timeout=7) as r:
            if not r.is_redirect:
                break
            url=urljoin(url,r.headers['Location'])
    raise Problem('لینک مستقیم پین رو از مرورگر کپی کن.')

def pin_image(url, folder):
    import html
    with requests.get(url,stream=True,timeout=9) as r:
        r.raise_for_status()
        page=r.raw.read(2000000,decode_content=True).decode('utf8','ignore')
    for tag in re.findall(r'<meta\s[^>]+>',page,re.I):
        if 'og:image' in tag:
            m=re.search(r"""content=["']([^"']+)""",tag)
            if m:
                src=html.unescape(m[1])
                if classify(src) and (urlsplit(src).hostname or '').endswith(('.pinimg.com','.cdninstagram.com','.fbcdn.net')):
                    if '.pinimg.com/' in src:
                        original=re.sub(r'pinimg.com/[^/]+/', 'pinimg.com/originals/',src,count=1)
                        try:
                            return direct(original,'jpg',folder)
                        except (Problem,requests.RequestException):
                            pass
                    return direct(src,'jpg',folder)
    raise Problem('عکس یا ویدیوی عمومی پست پیدا نشد.')

class TooBig(Exception):
    pass

def size(f):
    return f.get('filesize') or f.get('filesize_approx') or 0

def choices(formats,mux):
    usable=[f for f in formats if not f.get('has_drm') and f.get('protocol') in ('https','http','m3u8_native','m3u8') and size(f)<=LIMIT]
    audios=[a for a in reversed(usable) if a.get('vcodec')=='none' and a.get('acodec')!='none' and a['protocol']=='https']
    pairs=[]
    for v in usable:
        if v.get('vcodec')=='none':
            continue
        if v.get('acodec')!='none':
            pairs.append([v])
        elif mux and v['protocol']=='https':
            a=next((x for x in audios if size(x)+size(v)<=LIMIT-100000),None)
            if a:
                pairs.append([v,a])
    def quality(pair):
        f=pair[0]
        w,h=f.get('width') or 0,f.get('height') or 0
        return (w*h,max(w,h),f.get('fps') or 0,f.get('vbr') or f.get('tbr') or 0,len(pair)==1)
    return sorted(pairs,key=quality,reverse=True)

def fetch(url,folder):
    kind=classify(url)
    if not kind:
        raise Problem('لینک HTTPS معتبر بفرست.')
    if kind!='social':
        return direct(url,kind,folder)
    if urlsplit(url).hostname=='pin.it':
        url=pin_url(url)
    host=urlsplit(url).hostname
    photo=host.endswith(('.pinterest.com','.instagram.com')) or host in ('pinterest.com','instagram.com')
    import yt_dlp
    from yt_dlp.extractor import gen_extractor_classes
    if not any(ie.ie_key()!='Generic' and ie.suitable(url) for ie in gen_extractor_classes()):
        raise Problem('لینک خود پست یا فایل مستقیم رو بفرست.')
    def progress(d):
        if max(d.get('downloaded_bytes') or 0,d.get('total_bytes') or 0)>LIMIT:
            raise TooBig()
    options=dict(quiet=True,no_warnings=True,noprogress=True,noplaylist=True,
        playlist_items='1',cachedir=False,compat_opts={'no-certifi'},
        socket_timeout=10,retries=1,fragment_retries=1,extractor_retries=1,
        concurrent_fragment_downloads=2,skip_unavailable_fragments=False,
        hls_prefer_native=True,fixup='never',progress_hooks=[progress],
        allowed_extractors=['default','-generic'],format='bv*')
    with yt_dlp.YoutubeDL(options) as y:
        try:
            info=y.extract_info(url,download=False)
        except yt_dlp.utils.DownloadError:
            if photo:
                return pin_image(url,folder)
            raise
        if info.get('entries') is not None:
            info=next(iter(info['entries']),None)
        if not info:
            if photo:
                return pin_image(url,folder)
            raise Problem('پست قابل دریافت نیست.')
        if info.get('is_live'):
            raise Problem('پخش زنده پشتیبانی نمی‌شه.')
        pairs=choices(info.get('formats') or [info],bool(FF))
        if not pairs:
            raise Problem('نسخه با صدا زیر ۴۵ مگابایت پیدا نشد.')
        for pair in pairs:
            for p in Path(folder).iterdir():
                if p.is_file():
                    p.unlink()
            paths=[]
            try:
                for i,f in enumerate(pair):
                    ext=f.get('ext') or 'mp4'
                    if not re.fullmatch('[a-z0-9]{1,8}',ext):
                        raise Problem('پسوند ناشناخته.')
                    path=Path(folder)/('part%d.'%i+ext)
                    if not y.dl(str(path),f.copy())[0] or not path.is_file():
                        raise Problem('دریافت ویدیو کامل نشد.')
                    paths.append(path)
                if sum(p.stat().st_size for p in paths)>LIMIT:
                    continue
                if len(paths)==1:
                    return paths[0]
                out=Path(folder)/'clip.mp4'
                mux_local(paths,out)
                if out.exists() and 0<out.stat().st_size<=LIMIT:
                    return out
            except (TooBig,subprocess.CalledProcessError,subprocess.TimeoutExpired):
                continue
        raise Problem('نسخه قابل ارسال با صدا تا ۴۵ مگابایت پیدا نشد.')

FF=None
def mux_local(paths,out):
    args=[FF,'-nostdin','-loglevel','error']
    for p in paths:
        args.extend(['-protocol_whitelist','file','-format_whitelist','mov,matroska,webm,aac,mp3,ogg','-i',str(p)])
    subprocess.run(args+['-map','0:v:0','-map','1:a:0','-c','copy',str(out)],
                   check=True,timeout=18,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

def worker():
    global FF
    FF=shutil.which('ffmpeg')
    if not FF:
        try:
            import imageio_ffmpeg
            FF=imageio_ffmpeg.get_ffmpeg_exe()
        except (ImportError, RuntimeError):
            pass
    protect()
    for line in sys.stdin:
        try:
            url,folder=json.loads(line)
            with open(os.devnull,'w') as sink, contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                path=fetch(url,folder)
            result={'name':path.name}
        except Problem as e:
            result={'error':str(e)}
        except Exception as e:
            msg=str(e).lower()
            reason='دریافت فایل ممکن نشد. لینک مستقیم همون پست رو امتحان کن.'
            for key,label in [('no video','ویدیویی پیدا نشد.'),('429','محدودیت تعداد درخواست‌ها.'),('403','سایت دسترسی رو رد کرد.'),('login','سایت دسترسی بدون ورود نداد.'),('sign in','سایت تأیید ورود می‌خواد.'),('format','فرمت مناسب با سقف ۴۵ مگابایت پیدا نشد.'),('timed out','اتصال به سایت طول کشید.'),('unsupported','این لینک پشتیبانی نمی‌شه.'),('non-public','آدرس غیرعمومی مجاز نیست.')]:
                if key in msg:
                    reason=label
                    break
            result={'error':reason+' ('+type(e).__name__+')'}
        print(json.dumps(result),flush=True)

if __name__=='__main__' and sys.argv[1:]==['--worker']:
    worker()
    sys.exit()

load_dotenv(Path(__file__).with_name('.env'), interpolate=False)
app = Flask(__name__, static_folder=None)
app.config['MAX_CONTENT_LENGTH'] = 512000
TOKEN = os.getenv('BOT_TOKEN', '').strip()
OWNER = os.getenv('OWNER_ID', '').strip()
import time
status = {"connection":"starting","version":5}
child=None
cache={}
session=requests.Session()

def download(url,folder):
    global child
    if child is None or child.poll() is not None:
        env={k:v for k,v in os.environ.items() if k in ('PATH','LANG','VIRTUAL_ENV','PYTHONPATH','HOME')}
        child=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--worker'],
            env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
    child.stdin.write(json.dumps([url,folder])+'\n')
    child.stdin.flush()
    if not select.select([child.stdout],[],[],90)[0]:
        child.kill()
        child.wait()
        raise Problem('دانلود بیشتر از ۹۰ ثانیه طول کشید.')
    data=json.loads(child.stdout.readline())
    if 'error' in data:
        raise Problem(data['error'])
    path=Path(folder)/Path(data['name']).name
    if not 0<path.stat().st_size<=LIMIT:
        raise Problem('فایل خالی یا بیشتر از ۴۵ مگابایته.')
    return path

def send(kind, data, files=None):
    try:
        resp=session.post(f'https://api.telegram.org/bot{TOKEN}/send{kind.title()}',
                          data=data,files=files,timeout=(8,65),allow_redirects=False)
        if resp.status_code==400:
            return None
        if resp.status_code!=200:
            raise Problem('خطای ارسال تلگرام '+str(resp.status_code))
        return resp.json()['result']
    except requests.RequestException:
        raise Problem('اتصال به تلگرام هنگام ارسال قطع شد.')

def process(uid,url,kind,lock):
    with lock:
        t=time.monotonic()
        key=hashlib.sha256(url.encode()).digest()
        try:
            if key in cache:
                media,fid=cache[key]
                if send(media,{'chat_id':uid,media:fid}):
                    return
                cache.pop(key)
            threading.Thread(target=action,args=(uid,),daemon=True).start()
            with tempfile.TemporaryDirectory() as folder:
                path=download(url,folder)
                mid=time.monotonic()
                media={'.mp4':'video'}.get(path.suffix,'document')
                for tag in dict.fromkeys([media,'document']):
                    with path.open('rb') as stream:
                        result=send(tag,{'chat_id':uid},{tag:(path.name,stream)})
                    if result:
                        obj=result.get(tag)
                        if isinstance(obj,list):
                            obj=obj[-1]
                        if obj and 'file_id' in obj:
                            if len(cache)>=128:
                                cache.pop(next(iter(cache)))
                            cache[key]=(tag,obj['file_id'])
                        print('fetch %.1fs upload %.1fs'%(mid-t,time.monotonic()-mid),flush=True)
                        return
                raise Problem('تلگرام فایل رو نپذیرفت.')
        except Problem as e:
            tell(uid,str(e))
        except Exception as e:
            tell(uid,'خطای پردازش '+type(e).__name__)

def action(uid):
    try:
        requests.post(f'https://api.telegram.org/bot{TOKEN}/sendChatAction',
            data={'chat_id':uid,'action':'upload_video'},timeout=4,allow_redirects=False)
    except requests.RequestException:
        pass

def api(method, data, files=None, timeout=8):
    try:
        r = requests.post(f'https://api.telegram.org/bot{TOKEN}/{method}',
                          data=data, files=files, timeout=timeout, allow_redirects=False)
        if r.ok and r.json().get('ok'):
            return True
        print(method, 'HTTP', r.status_code, flush=True)
    except (requests.RequestException, ValueError):
        print(method, 'network error', flush=True)
    return False

def tell(uid, text):
    ok = api('sendMessage', {'chat_id':uid, 'text':text})
    status['reply'] = 'sent' if ok else 'failed'
    return ok

@app.get('/')
def index():
    return dict(status), 200, {'Cache-Control':'no-store'}

def handle(update):
    msg = update.get('message',{})
    uid = str(msg.get('from',{}).get('id',''))
    if not uid.isdigit() or msg.get('chat',{}).get('type')!='private':
        return '',200
    text = msg.get('text','').strip()
    if text in ('/start','/id'):
        tell(uid, 'شناسه تلگرام شما: '+uid+'\n'+('لینک عمومی عکس، ویدیو یا فایل مجاز رو بفرست. بالاترین کیفیت قابل ارسال تا ۴۵ مگابایت انتخاب می‌شه.' if uid==OWNER else 'ربات در حالت تست خصوصی است.'))
    elif uid==OWNER:
        match=re.search(r'https://[^\s<>]+',text)
        if match:
            text=match.group().rstrip('.,،!؟)')
        kind = classify(text)
        if not kind:
            tell(uid,'لینک HTTPS خود پست یا فایل رو بفرست.')
        else:
            lock = open(Path(tempfile.gettempdir()) / 'antbot.busy','a')
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                lock.close()
                tell(uid,'درخواست قبلی هنوز تموم نشده.')
            else:
                threading.Thread(target=process,args=(uid,text,kind,lock),daemon=True).start()
    return '',200

def call(method, **params):
    r = requests.post(f'https://api.telegram.org/bot{TOKEN}/{method}',
                      data=params, timeout=(6,38), allow_redirects=False)
    if r.status_code != 200:
        status['connection'] = f'{method} HTTP {r.status_code}'
        return None
    return r.json()['result']

def poll():
    if not re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]{20,}', TOKEN):
        status['connection']='BOT_TOKEN missing or invalid format'
        return
    with open(Path(tempfile.gettempdir())/'telegram-poll.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        offset=0
        ready=False
        while True:
            try:
                if not ready:
                    bot=call('getMe')
                    if not bot or not call('deleteWebhook',drop_pending_updates='false'):
                        time.sleep(20)
                        continue
                    status['bot']='@'+bot['username']
                    ready=True
                status['connection']='polling'
                batch=call('getUpdates',offset=offset,timeout=22,allowed_updates='["message"]')
                if batch is None:
                    time.sleep(15)
                    continue
                for update in batch:
                    offset=update['update_id']+1
                    handle(update)
            except Exception as exc:
                status['connection']=type(exc).__name__
                time.sleep(12)

threading.Thread(target=poll,daemon=True).start()
