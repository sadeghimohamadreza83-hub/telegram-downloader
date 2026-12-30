import os, threading, shutil, requests
from flask import Flask
app = Flask(__name__, static_folder=None)
@app.get('/')
def health():
    return 'Test online. See deployment logs.'
def check():
    print('FFmpeg available:', bool(shutil.which('ffmpeg')), flush=True)
    for host in ('api.telegram.org','www.youtube.com','www.instagram.com','www.tiktok.com'):
        try:
            with requests.get('https://'+host+'/',stream=True,allow_redirects=False,timeout=6) as r:
                print(host,'HTTP',r.status_code,flush=True)
        except requests.RequestException as e:
            print(host,type(e).__name__,flush=True)
threading.Thread(target=check,daemon=True).start()
if __name__=='__main__':
    app.run(host='0.0.0.0',port=int(os.getenv('PORT','8080')))
