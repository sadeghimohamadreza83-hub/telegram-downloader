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
status = {"connection":"starting"}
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
    ok = api('sendMessage', {'chat_id':uid, 'text':text})
    status['reply'] = 'sent' if ok else 'failed'
    return ok
