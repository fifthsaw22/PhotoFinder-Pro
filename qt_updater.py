import base64, json, ssl, urllib.request, re, hashlib, subprocess, tempfile, pathlib, os
import certifi
VERSION='0.5.4'
API='https://api.github.com/repos/fifthsaw22/PhotoFinder-Pro/contents/'
def fetch(name,ref):
 url=API+name+'?ref='+ref
 req=urllib.request.Request(url,headers={'User-Agent':'PhotoFinder-Pro','Accept':'application/vnd.github+json','Cache-Control':'no-cache'})
 with urllib.request.urlopen(req,timeout=30,context=ssl.create_default_context(cafile=certifi.where())) as r:
  obj=json.load(r)
 data=base64.b64decode(obj['content'])
 if hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()!=obj['sha']:raise ValueError('Ошибка проверки файла')
 return data
def check():
 m=json.loads(fetch('qt-updates.json','qt-macos'))
 if not re.fullmatch(r'\d+\.\d+\.\d+',m['version']) or not re.fullmatch(r'[a-f0-9]{40}',m['commit']):raise ValueError('Некорректное обновление')
 return m if tuple(map(int,m['version'].split('.')))>tuple(map(int,VERSION.split('.'))) else None
def install(m,notify):
 python=pathlib.Path.home()/'Desktop/PhotoFinder_Qt/.venv/bin/python'
 if not python.is_file():raise RuntimeError('Не найдено окружение сборки PhotoFinder_Qt')
 dest=pathlib.Path.home()/'Applications'; dest.mkdir(exist_ok=True)
 target=dest/('PhotoFinder Pro '+m['version']+'.app')
 if target.exists():raise RuntimeError('Эта версия уже существует в папке ~/Applications')
 with tempfile.TemporaryDirectory(prefix='photofinder-') as tmp:
  p=pathlib.Path(tmp)
  for name in ('qt_app.py','engine.py','qt_updater.py'):
   data=fetch(name,m['commit']); compile(data,name,'exec'); (p/name).write_bytes(data)
  notify('Сборка новой версии (несколько минут)...')
  log=pathlib.Path.home()/'Library/Logs/PhotoFinder-update.log'; log.parent.mkdir(exist_ok=True)
  with log.open('w') as f:
   subprocess.run([str(python),'-m','PyInstaller','--noconfirm','--windowed','--name','PhotoFinder Pro','--osx-bundle-identifier','com.photofinder.pro','qt_app.py'],cwd=p,stdout=f,stderr=subprocess.STDOUT,check=True)
  app=p/'dist/PhotoFinder Pro.app'
  subprocess.run(['/usr/bin/codesign','--verify','--deep',str(app)],check=True)
  staging=pathlib.Path(tempfile.mkdtemp(prefix='.photofinder-',dir=dest))
  try:
   candidate=staging/'PhotoFinder Pro.app'
   subprocess.run(['/usr/bin/ditto',str(app),str(candidate)],check=True)
   os.rename(candidate,target)
  finally:
   import shutil
   shutil.rmtree(staging)
 return str(target)
