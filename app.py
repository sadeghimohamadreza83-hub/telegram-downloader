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
import time
status = {"connection":"starting","version":3}
HOSTS = {'youtube.com','www.youtube.com','m.youtube.com','youtu.be',
         'instagram.com','www.instagram.com','www.tiktok.com','tiktok.com','vm.tiktok.com','vt.tiktok.com'}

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
                '--use-extractors','youtube,instagram,tiktok,vm.tiktok','--retries','1',
                '--max-filesize','45000000','-f',
                'b[ext=mp4][protocol=https][height<=?720][filesize<=?45000000]/b[ext=mp4][protocol=https][filesize<=?45000000]/bv*[ext=mp4][protocol=https][filesize<=?45000000]',
                '-o',str(path),'--',url]
        env = {k:v for k,v in os.environ.items() if k in
               ('PATH','HOME','LANG','VIRTUAL_ENV','PYTHONPATH')}
        result = subprocess.run(args, cwd=folder, env=env, timeout=75,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        log = result.stdout.decode(errors='replace').lower()
        if (path.exists() and path.stat().st_size>45000000) or 'max-filesize' in log or 'larger than max' in log:
            raise ValueError('حجم از سقف ۴۵ مگابایت بیشتره.')
        if result.returncode or not path.exists() or not path.stat().st_size:
            for key, reason in [
                ('no module named yt_dlp','کتابخانه yt-dlp نصب نشده.'),
                ('no space left','دیسک هاست پر شده.'),
                ('429','سایت تعداد درخواست‌ها رو محدود کرده.'),
                ('login','سایت محدودیت دسترسی یا نیاز به ورود گزارش کرده.'),
                ('sign in','سایت تأیید ورود می‌خواد.'),
                ('403','سایت دسترسی هاست رو رد کرده.'),
                ('format is not available','نسخه MP4 قابل دانلود با این تنظیمات پیدا نشد.'),
                ('unsupported url','لینک پشتیبانی نمی‌شه. آدرس مستقیم پست رو بفرست.'),
                ('timed out','سایت به موقع جواب نداد.')]:
                if key in log:
                    raise ValueError(reason)
            raise ValueError('دانلود از سایت ناموفق بود. کد خروج '+str(result.returncode))
        tell(uid,'دانلود انجام شد، دارم به تلگرام می‌فرستم.')

        with path.open('rb') as video:
            if api('sendVideo', {'chat_id':uid}, {'video':('clip.mp4',video,'video/mp4')}, 60):
                return True
            video.seek(0)
            return api('sendDocument', {'chat_id':uid}, {'document':('clip.mp4',video,'video/mp4')}, 60)

def process(uid, url, kind, lock):
    with lock:
        try:
            if kind=='social':
                ok = clip(uid,url)
            else:
                ok = api('send'+kind.title(), {'chat_id':uid,kind:url}, timeout=40)
        except subprocess.TimeoutExpired:
            return tell(uid,'دانلود بیشتر از ۷۵ ثانیه طول کشید.')
        except ValueError as exc:
            return tell(uid,str(exc))
        except Exception as exc:
            return tell(uid,'خطای اجرای برنامه '+type(exc).__name__)
        if not ok:
            tell(uid,'دانلود انجام شد ولی ارسال فایل به تلگرام شکست خورد.' if kind=='social' else 'تلگرام نتونست فایل رو از این لینک مستقیم دریافت کنه. لینک عمومی کوچک‌تر با پسوند درست بفرست.')

def handle(update):
    msg = update.get('message',{})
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
