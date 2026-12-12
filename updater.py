import time, json, hashlib, urllib.request, re, os, sys, shutil, tempfile, pathlib, ssl
BASE='https://raw.githubusercontent.com/fifthsaw22/PhotoFinder-Pro/'
VERSION='0.4.4'
def read(url):
 with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'PhotoFinder-Updater/0.4'}),timeout=20) as r:
  data=r.read(8_000_001)
  if len(data)>8_000_000: raise ValueError('Файл слишком большой')
  return data
def version(v):
 if not re.fullmatch(r'\d+\.\d+\.\d+',v): raise ValueError('Некорректная версия')
 return tuple(map(int,v.split('.')))
def check():
 import base64
 response=json.loads(read('https://api.github.com/repos/fifthsaw22/PhotoFinder-Pro/contents/updates.json'))
 m=json.loads(base64.b64decode(response['content']))
 return m if version(m['version'])>version(VERSION) else None
def install(m):
 ref=m['commit']; files=m['files']
 if not re.fullmatch('[a-f0-9]{40}',ref) or set(files)!={'app.py','updater.py'}: raise ValueError('Некорректный пакет')
 folder=pathlib.Path(__file__).resolve().parent
 with tempfile.TemporaryDirectory(dir=folder) as temp:
  stage=pathlib.Path(temp)
  for name,digest in files.items():
   data=read(BASE+ref+'/'+name)
   if hashlib.sha256(data).hexdigest()!=digest: raise ValueError('Контрольная сумма не совпадает')
   compile(data,name,'exec'); (stage/name).write_bytes(data)
  backup=folder/'.update-backup';backup.mkdir(exist_ok=True)
  for name in files: shutil.copy2(folder/name,backup/name)
  try:
   for name in files: os.replace(stage/name,folder/name)
  except Exception:
   for name in files: shutil.copy2(backup/name,folder/name)
   raise
