import base64, json, ssl, urllib.request, re, hashlib, subprocess, tempfile, pathlib, os
import urllib.parse
import certifi, sys, shutil, urllib.error, time
VERSION='0.11.2'
API='https://api.github.com/repos/fifthsaw22/PhotoFinder-Pro/contents/'
RAW='https://raw.githubusercontent.com/fifthsaw22/PhotoFinder-Pro/'
def dns_fetch(address,accept):
 import ipaddress
 host=urllib.parse.urlsplit(address).hostname
 if host not in ('raw.githubusercontent.com','api.github.com'):raise ValueError('Unexpected host')
 errors=[]
 for resolver in ('1.1.1.1','8.8.8.8'):
  try:
   output=subprocess.check_output(['/usr/bin/dig','@'+resolver,host,'A','+short','+time=3','+tries=1'],timeout=5,text=True)
   for line in output.splitlines():
    try: ip=ipaddress.IPv4Address(line.strip())
    except ValueError:continue
    if not ip.is_global:continue
    try:
     data=subprocess.check_output(['/usr/bin/curl','--fail','--silent','--show-error','--connect-timeout','8','--max-time','20','--max-filesize','1048576','--resolve',host+':443:'+str(ip),'-H','Accept: '+accept,'-H','User-Agent: PhotoFinder-Pro',address],timeout=25,stderr=subprocess.PIPE)
     if not data or len(data)>1048576:raise ValueError('Invalid response size')
     return data
    except (OSError,ValueError,subprocess.SubprocessError) as ex:errors.append(str(ex))
  except (OSError,subprocess.SubprocessError) as ex:errors.append(str(ex))
 raise RuntimeError('DNS fallback: '+' / '.join(errors))
def fetch(name,ref,fresh=False):
 url=RAW+ref+'/'+name
 if fresh:url+='?v='+str(time.time_ns())
 errors=[]
 for address in (url,API+name+'?ref='+ref):
  try:
   req=urllib.request.Request(address,headers={'User-Agent':'PhotoFinder-Pro','Cache-Control':'no-cache','Accept':'application/vnd.github.raw+json' if address.startswith(API) else '*/*'})
   with urllib.request.urlopen(req,timeout=15,context=ssl.create_default_context(cafile=certifi.where())) as r:
    data=r.read(1048577)
    if not data or len(data)>1048576:raise ValueError('Некорректный размер файла')
    return data
  except (OSError,ValueError) as ex:errors.append(req.host+': '+str(ex))
  try:return dns_fetch(address,'application/vnd.github.raw+json' if address.startswith(API) else '*/*')
  except Exception as ex:errors.append(str(ex))
 raise RuntimeError('Не удалось получить '+name+'. '+' / '.join(errors))
def check():
 env=dict(os.environ,GIT_TERMINAL_PROMPT='0')
 errors=[]
 refs=[]
 try:
  ref=subprocess.check_output(['/usr/bin/git','ls-remote','https://github.com/fifthsaw22/PhotoFinder-Pro.git','refs/heads/qt-macos'],env=env,timeout=8,text=True,stderr=subprocess.DEVNULL).split()[0]
  if not re.fullmatch(r'[a-f0-9]{40}',ref):raise ValueError('Некорректный ref')
  refs.append(ref)
 except Exception as ex:errors.append('Git: '+str(ex))
 refs.append('qt-macos')
 for ref in refs:
  try:
   m=json.loads(fetch('qt-updates.json',ref,fresh=(ref=='qt-macos')))
   if not re.fullmatch(r'\d+\.\d+\.\d+',m['version']) or not re.fullmatch(r'[a-f0-9]{40}',m['commit']):raise ValueError('Некорректное обновление')
   for name in ('qt_app.py','engine.py','qt_updater.py','remote_agent.py'):
    if not re.fullmatch(r'[a-f0-9]{64}',m['sha256'][name]):raise ValueError('Некорректная контрольная сумма: '+name)
   return m if tuple(map(int,m['version'].split('.')))>tuple(map(int,VERSION.split('.'))) else None
  except Exception as ex:errors.append('HTTPS: '+str(ex))
 raise RuntimeError('Не удалось проверить обновление через Git или HTTPS. Проверьте подключение к GitHub. '+ '; '.join(errors))
def install(m,notify):
 python=pathlib.Path.home()/'Desktop/PhotoFinder_Qt/.venv/bin/python'
 if not python.is_file():raise RuntimeError('Не найдено окружение сборки PhotoFinder_Qt')
 dest=pathlib.Path.home()/'Applications'; dest.mkdir(exist_ok=True)
 target=dest/('.PhotoFinder-next-'+m['version']+'.app')
 if target.exists():raise RuntimeError('Эта версия уже существует в папке ~/Applications')
 with tempfile.TemporaryDirectory(prefix='photofinder-') as tmp:
  p=pathlib.Path(tmp)
  for name in ('qt_app.py','engine.py','qt_updater.py','remote_agent.py'):
   try:
    data=fetch(name,m['commit'])
   except urllib.error.HTTPError as ex:
    if ex.code in (403,429):raise RuntimeError('Лимит GitHub исчерпан. Повторите обновление позже.') from ex
    raise
   if hashlib.sha256(data).hexdigest()!=m.get('sha256',{}).get(name):raise ValueError('Ошибка контрольной суммы: '+name)
   compile(data,name,'exec'); (p/name).write_bytes(data)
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

def activate(candidate):
 dest=pathlib.Path.home()/'Applications'
 target=dest/'PhotoFinder Pro.app'
 backupdir=dest/'.PhotoFinder-backups'
 backupdir.mkdir(exist_ok=True)
 backup=backupdir/('PhotoFinder Pro '+VERSION+'-'+str(os.getpid())+'.app')
 script=r'''
pid="$1"; candidate="$2"; target="$3"; backup="$4"
while kill -0 "$pid" 2>/dev/null; do sleep 1; done
if [ -e "$target" ]; then
 /bin/mv "$target" "$backup" || exit 1
fi
if ! /bin/mv "$candidate" "$target"; then
 [ ! -e "$backup" ] || /bin/mv "$backup" "$target"
 exit 1
fi
if ! /usr/bin/open -n "$target"; then
 /bin/mv "$target" "$candidate"
 if [ -e "$backup" ]; then
  /bin/mv "$backup" "$target" && /usr/bin/open -n "$target"
 fi
 exit 1
fi
'''
 log=pathlib.Path.home()/'Library/Logs/PhotoFinder-activate.log'
 with log.open('a') as f:
  subprocess.Popen(['/bin/bash','-c',script,'photofinder',str(os.getpid()),candidate,str(target),str(backup)],stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
