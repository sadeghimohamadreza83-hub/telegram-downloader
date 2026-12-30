import os, hmac, re, sys, tempfile, subprocess, threading, fcntl
from pathlib import Path
from urllib.parse import urlsplit
import requests
from flask import Flask, request
from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name('.env'), interpolate=False)
app = Flask(__name__, static_folder=None)
app.config['MAX_CONTENT_LENGTH'] = 512000
TOKEN = os.getenv('BOT_TOKEN', '').strip()
OWNER = os.getenv('OWNER_ID', '').strip()
SECRET = hmac.digest(TOKEN.encode(), b'mmdof-webhook-v1', 'sha256').hex()
URL = 'https://telegram-downloader.antilak.com/hook'
HOSTS = {'youtube.com','www.youtube.com','m.youtube.com','youtu.be',
         'instagram.com','www.instagram.com','www.tiktok.com','tiktok.com'}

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
    return api('sendMessage', {'chat_id':uid, 'text':text})

def register():
    if not api('getMe', {}):
        print('getMe failed',flush=True)
        return
    ok = api('setWebhook', {'url':URL, 'secret_token':SECRET,
             'allowed_updates':'["message"]', 'max_connections':2})
    print('Webhook OK' if ok else 'Webhook failed', flush=True)

@app.get('/')
def index():
    return 'Downloader online'

def classify(url):
    if len(url)>2048 or re.search(r'[\s\\\x00-\x1f]', url):
        return None
    try:
        u = urlsplit(url)
        if u.scheme!='https' or not u.hostname or u.netloc.lower()!=u.hostname:
            return None
    except ValueError:
        return None
    if u.hostname in HOSTS:
        return 'social'
    return {'.mp4':'video','.pdf':'document','.zip':'document',
            '.jpg':'photo','.jpeg':'photo','.png':'photo'}.get(Path(u.path).suffix.lower())

def clip(uid, url):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)/'video.mp4'
        args = [sys.executable,'-m','yt_dlp','--ignore-config','--no-playlist',
                '--playlist-items','1','--no-cache-dir','--no-progress',
                '--use-extractors','Youtube,Instagram,TikTok','--retries','1',
                '--max-filesize','45000000','-f',
                'best[ext=mp4][protocol=https][height<=720][filesize<=?45000000]',
                '-o',str(path),'--',url]
        env = {k:v for k,v in os.environ.items() if k in
               ('PATH','HOME','LANG','VIRTUAL_ENV','PYTHONPATH')}
        result = subprocess.run(args, cwd=folder, env=env, timeout=75,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if result.returncode or not path.exists() or not 0<path.stat().st_size<=45000000:
            return False
        with path.open('rb') as video:
            return api('sendVideo', {'chat_id':uid}, {'video':('clip.mp4',video,'video/mp4')}, 60)

def process(uid, url, kind, lock):
    with lock:
        try:
            if kind=='social':
                ok = clip(uid,url)
            else:
                ok = api('send'+kind.title(), {'chat_id':uid,kind:url}, timeout=40)
        except Exception:
            ok = False
        if not ok:
            tell(uid,'ارسال نشد. یک لینک عمومی کوچک‌تر امتحان کن. ممکنه سایت دانلود رو محدود کرده باشه یا فرمت مناسب موجود نباشه.')

@app.post('/hook')
def hook():
    supplied = request.headers.get('X-Telegram-Bot-Api-Secret-Token','')
    if not TOKEN or not hmac.compare_digest(supplied.encode(),SECRET.encode()):
        return '',403
    msg = (request.get_json(silent=True) or {}).get('message',{})
    uid = str(msg.get('from',{}).get('id',''))
    if not uid.isdigit() or msg.get('chat',{}).get('type')!='private':
        return '',200
    text = msg.get('text','').strip()
    if text in ('/start','/id'):
        tell(uid, 'شناسه تلگرام شما: '+uid+'\n'+('لینک عمومی ویدیویی که اجازه دانلودش رو داری بفرست.' if uid==OWNER else 'ربات در حالت تست خصوصی است.'))
    elif uid==OWNER:
        kind = classify(text)
        if not kind:
            tell(uid,'یک لینک HTTPS از یوتیوب، اینستاگرام، تیک‌تاک یا لینک مستقیم MP4، عکس، ZIP یا PDF بفرست.')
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

if re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]{20,}', TOKEN):
    threading.Thread(target=register,daemon=True).start()
else:
    print('Set BOT_TOKEN and restart',flush=True)
