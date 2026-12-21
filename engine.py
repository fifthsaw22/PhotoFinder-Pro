import urllib.request as u, urllib.parse as p,json,threading,queue,os,hashlib,io,csv
from PIL import Image
import certifi, ssl, re
import time, urllib.error, webbrowser
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from collections import defaultdict
last_request=defaultdict(float)
api_cache={}
page_search_cache={}
cache_lock=threading.Lock()
host_locks={}
host_locks_guard=threading.Lock()
host_cooldown=defaultdict(float)
result_lock=threading.Lock()
task_local=threading.local()
MAX_WORKERS=4
class RateLimit(Exception): pass
Q=queue.Queue(); results=[]; seen=set(); stop=threading.Event()

def cancelled():
 event=getattr(task_local,'cancel',None)
 return stop.is_set() or (event is not None and event.is_set())

def wait_cancel(seconds):
 deadline=time.monotonic()+max(0,seconds)
 while not cancelled():
  remain=deadline-time.monotonic()
  if remain<=0:return False
  stop.wait(min(0.1,remain))
 return True

def get(url):
 host=p.urlsplit(url).hostname or ''
 with host_locks_guard:lock=host_locks.setdefault(host,threading.Lock())
 while not lock.acquire(timeout=0.1):
  if cancelled():raise InterruptedError('Остановлено')
 try:
  if cancelled():raise InterruptedError('Остановлено')
  if host_cooldown[host]>time.monotonic():raise RateLimit(f'{host}: источник временно приостановлен')
  for attempt in range(3):
   delay=max(0,1.5-(time.monotonic()-last_request[host]))
   if wait_cancel(delay):raise InterruptedError('Остановлено')
   last_request[host]=time.monotonic()
   try:
    with u.urlopen(u.Request(url,headers={'User-Agent':'PhotoFinderPersonal/0.3 (personal desktop image research)'}),timeout=30,context=ssl.create_default_context(cafile=certifi.where())) as r:return r.read(40*1024*1024+1)
   except u.HTTPError as ex:
    if ex.code not in (429,503):raise
    raw=ex.headers.get('Retry-After','')
    try:wait=float(raw)
    except ValueError:
     try:wait=(parsedate_to_datetime(raw)-datetime.now(timezone.utc)).total_seconds()
     except Exception:wait=60*(2**attempt)
    wait=max(5,wait)
    host_cooldown[host]=time.monotonic()+wait
    # Longer service pauses should not hold up the whole search.
    if attempt==2 or wait>30:raise RateLimit(f'{host}: HTTP {ex.code}; источник приостановлен, повторите позже')
    Q.put(('log',f'{host}: HTTP {ex.code}, ожидание {wait:.0f} сек.'))
    if wait_cancel(wait):raise InterruptedError('Остановлено')
 finally:lock.release()

def cache_read(cache,key):
 with cache_lock:
  item=cache.get(key)
  return item[1] if item and time.monotonic()-item[0]<1800 else None

def cache_write(cache,key,value,maxsize):
 with cache_lock:
  if len(cache)>=maxsize and key not in cache:cache.pop(next(iter(cache)))
  cache[key]=(time.monotonic(),value)

def api(base,params):
 url=base+'?'+p.urlencode(params)
 cached=cache_read(api_cache,url)
 if cached is not None:return cached
 d=json.loads(get(url))
 if 'error' in d:raise RuntimeError(str(d['error']))
 cache_write(api_cache,url,d,512)
 return d
def commons(s):
 d=api('https://commons.wikimedia.org/w/api.php',dict(action='query',generator='search',gsrsearch=contextual(s),gsrnamespace=6,gsrlimit=50,prop='imageinfo',iiprop='url|extmetadata|size|mime',iiurlwidth=1920,format='json'))
 pages=d.get('query',{}).get('pages',{});Q.put(('log',f'Wikimedia: {len(pages)} результатов API'))
 for x in sorted(pages.values(),key=lambda x:x.get('index',9999)):
  a=x.get('imageinfo',[{}])[0]; m=a.get('extmetadata',{});
  if a.get('mime') not in ('image/jpeg','image/png','image/webp','image/tiff'):continue
  yield (a.get('thumburl') or a.get('url'),a.get('descriptionurl'),m.get('LicenseShortName',{}).get('value','Unknown'),x.get('title',''))
def openverse(s):
 for page in range(1,6):
  d=api('https://api.openverse.org/v1/images/',dict(q=contextual(s),page_size=20,page=page))
  for a in d.get('results',[]):yield (a.get('url'),a.get('foreign_landing_url'),a.get('license','Unknown'),a.get('title',''))
def loc(s):
 d=api('https://www.loc.gov/photos/',dict(q=s,fo='json',c=50))
 for a in d.get('results',[]):
  urls=a.get('image_url',[])
  if urls:yield (urls[-1],a.get('id'),a.get('rights_advisory','Unknown'),a.get('title',''))
def archive(s):
 d=api('https://archive.org/advancedsearch.php',{'q':'mediatype:image AND ('+s.replace(':',' ')+')','fl[]':'identifier,title,licenseurl','rows':50,'output':'json'})
 for a in d.get('response',{}).get('docs',[]):
  ident=a.get('identifier')
  if not ident:continue
  ident=p.quote(ident,safe='')
  yield ('https://archive.org/services/img/'+ident,'https://archive.org/details/'+ident,a.get('licenseurl') or 'Unknown',a.get('title',''))
def script_queries(text):
 # Literal mentions only. Search hints are not photo attribution.
 found={}
 def add(q,score):
  q=' '.join(q.split()).strip(' «»')
  if not q:return
  key=q.lower().replace('ё','е')
  if key in found:found[key][1]+=1;return
  found[key]=[q,1,score]
 for sentence in re.split(r'[\n.!?]+',text):
  sentence=sentence.strip()
  if not sentence or re.match(r'^(?:глава|пролог|эпилог)\b',sentence,re.I):continue
  normalized=group_key(sentence)
  for city,groups in GROUPS.items():
   for aliases in groups:
    if any(re.search(r'\b'+re.escape(group_key(alias))+r'\b',normalized) for alias in aliases):
     add(aliases[0]+' ОПГ '+city,4)
  for name in re.findall(r'\b[А-ЯЁ][а-яё]{2,}(?:\s+[А-ЯЁ][а-яё]{2,}){1,2}\b',sentence):
   if not group_context(name):add(name,3)
  for name in re.findall(r'\b[А-ЯЁ][а-яё]+(?:ская|ское|ские)\s+ОПГ\b',sentence):
   add(name,4)
  years=re.findall(r'\b(?:19\d{2}|20[0-2]\d)\b',sentence)
  if years:
   for city in GROUPS:
    if city.lower() in sentence.lower():add(city+' '+years[0],2)
 ranked=sorted(found.values(),key=lambda row:(-row[2],-row[1]))
 return [row[0] for row in ranked[:80]]
def has_caption(title):
 value=str(title or "").strip()
 return bool(value) and not value.casefold().startswith(("без подписи", "unknown"))

def relevance(query,title):
 def tokens(value):
  return set(re.findall(r'[а-яa-z0-9]{3,}',str(value).lower().replace('ё','е')))
 wanted=tokens(query)-{'фото','фотография','архив','архивные','photo','photos','archive','год','годы','годов','года'}
 words=tokens(title)
 def match(t):
  if t in words:return True
  # Conservative Russian inflection matching, not identity verification.
  return bool(re.fullmatch('[а-я]{5,}',t)) and any(re.fullmatch('[а-я]{5,}',w) and t[:5]==w[:5] and abs(len(t)-len(w))<=3 for w in words)
 return round(100*sum(match(t) for t in wanted)/max(1,len(wanted)))
def source_candidates(source,s,start_year,end_year):
 from itertools import chain,islice
 return islice(chain.from_iterable(source(q,start_year,end_year) if source in (russian_photo,pastvu) else source(q) for q in variants(s)),120)

def valid_candidate(url,title,query,strict,lo,hi):
 if not url or p.urlsplit(url).scheme not in ('http','https'):return False
 label=re.sub(r'[_-]+',' ',str(title)).lower()
 if re.search(r'\b(?:кадр из|сериал\w*|кинофильм\w*|постер\w*|нейросеть|ai generated|film still|movie poster|tv series|fan art)\b',label):return False
 if re.search(r'\b(?:coat of arms|constituencies|flag of|map of|maps|postage stamp|postage stamps|banknote|passport|decree|diagram|heraldry|герб\w*|флаг\w*|карт[аы]|марка|почтовые марки|банкнот\w*|указ\w*|схема)\b',label) or p.urlsplit(url).path.lower().endswith(('.svg','.pdf','.gif','.djvu')):return False
 years=[int(y) for y in re.findall(r'\b(?:19\d{2}|20[0-2]\d)\b',label)]
 return not strict or (has_caption(title) and relevance(query,title)>=70 and (not years or any(lo<=y<=hi for y in years)))

def source_batch(source,candidates,budget,quota,s,w,h,strict,words,lo,hi,query_done):
 # Only one thread may consume a particular generator at a time.
 task_local.cancel=query_done
 accepted=0; scanned=0; rejected=0; small=0; duplicates=0
 try:
  if cancelled():return 'done'
  while accepted<budget and not cancelled():
   url,link,license,title=next(candidates); scanned+=1
   if cancelled():break
   if not valid_candidate(url,title,words or s,strict,lo,hi):rejected+=1;continue
   try:
    data=get(url)
    if cancelled():break
    if len(data)>40*1024*1024:continue
    with Image.open(io.BytesIO(data)) as original:
     im=original.convert('RGB')
    im.thumbnail((1920,1920))
    if im.width<w or im.height<h:
     small+=1; Q.put(('log',f'Маленькое изображение: {title} ({im.width}x{im.height})'));continue
    px=list(im.resize((9,8)).convert('L').getdata())
    key=sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8))
    # Admission and queue insertion are atomic across all source workers.
    with result_lock:
     if cancelled() or len(seen)>=quota:return 'done'
     if any((key^k).bit_count()<=4 for k in seen):duplicates+=1;continue
     seen.add(key);Q.put(('image',(im,url,link,license,title,s)))
     accepted+=1
     if len(seen)>=quota:query_done.set()
   except (RateLimit,InterruptedError):raise
   except Exception as ex:Q.put(('log',f'Ошибка загрузки {title}: {ex}'))
  return 'done' if cancelled() else 'more'
 except (StopIteration,InterruptedError):return 'done'
 except RateLimit as ex:Q.put(('log',str(ex)));return 'blocked'
 except urllib.error.HTTPError as ex:
  Q.put(('log',source.__name__+': '+str(ex)))
  return 'blocked' if ex.code in (401,403,429) else 'done'
 except Exception as ex:Q.put(('log',source.__name__+': '+str(ex)));return 'done'
 finally:
  Q.put(('log',f'{source.__name__}: просмотрено {scanned}, принято {accepted}, фильтр {rejected}, размер {small}, дубликаты {duplicates}'))
  task_local.cancel=None

def worker(queries,limit,w,h,sources,strict=False,start_year=1980,end_year=2009):
 from concurrent.futures import ThreadPoolExecutor
 yandex_blocked.clear()
 duck_blocked.clear()
 bing_blocked.clear()
 with index_attempts_lock:index_attempts.clear()
 try:
  if not queries or not sources:return
  sources=list(dict.fromkeys(sources))
  blocked=set()
  initial=len(seen)
  if initial>=limit:return
  with ThreadPoolExecutor(max_workers=min(MAX_WORKERS,len(sources)),thread_name_prefix='PhotoFinder') as pool:
   for idx,s in enumerate(queries):
    if stop.is_set():return
    quota=initial+((limit-initial)*(idx+1)+len(queries)-1)//len(queries)
    if len(seen)>=quota:continue
    words,lo,hi=archive_query(s,start_year,end_year)
    query_done=threading.Event()
    active={source:source_candidates(source,s,start_year,end_year) for source in sources if source not in blocked}
    Q.put(('log',f'Запрос {idx+1}/{len(queries)}: {s} — источников: {len(active)}, одновременно до {MAX_WORKERS}'))
    try:
     # Give all sources an initial share, then redistribute unused slots.
     # A source resumes its generator rather than repeating network searches.
     while active and not stop.is_set() and not query_done.is_set():
      remaining=quota-len(seen)
      if remaining<=0:break
      budget=max(1,(remaining+len(active)-1)//len(active))
      futures={source:pool.submit(source_batch,source,candidates,budget,quota,s,w,h,strict,words,lo,hi,query_done) for source,candidates in active.items()}
      for source,future in futures.items():
       state=future.result()
       if state=='blocked':blocked.add(source)
       if state!='more':active.pop(source,None)
    finally:
     query_done.set()
     for candidates in active.values():
      # Normally all futures have been joined; generators carry no open sockets.
      try:candidates.close()
      except (AttributeError,ValueError):pass
 finally:Q.put(('done',{'stopped':stop.is_set()}))

# Context aliases for the documentary test corpus; not identity verification.
ALIASES={'тяп-ляп':'Тяп-ляп ОПГ Казань','сергей антипов':'Сергей Антипов Тяп-ляп Казань','хади такташ':'Хади Такташ ОПГ Казань','радик галиакберов':'Радик Галиакберов Раджа ОПГ','сергей тимофеев':'Сергей Тимофеев Сильвестр Ореховская ОПГ'}
# Documentary research vocabulary: search hints, not verified photo attribution.
GROUPS={
 'Казань': [('Тяп-ляп','тяп ляп'),('Хади Такташ','хадитакташ'),('Жилка',),('Севастопольские','севастопольская','севастопольское'),('Борисково','борисковские'),('Перваки','перваковская'),('Квартала','кварталовские'),('Низы','низовские')],
 'Москва': [('Ореховская','ореховские','ореховское'),('Солнцевская','солнцевские','солнцевское'),('Медведковская','медведковские'),('Измайловская','измайловские'),('Коптевская','коптевские'),('Бауманская','бауманские'),('Таганская','таганские'),('Люберецкая','люберецкие')],
 'Санкт-Петербург': [('Тамбовская','тамбовские'),('Малышевская','малышевские'),('Великолукская','великолукские')],
 'Екатеринбург': [('Уралмаш','уралмашевская'),('Центровые','центровская')],
 'Тольятти': [('Волговская','волговские'),('Купеевская','купеевские'),('Напарниковская','напарниковские')],
 'Рязань': [('Слоновская','слоны')],
 'Самара': [('Законовская','законовские')],
 'Кущёвская': [('Цапковская','цапки')],
 'Комсомольск-на-Амуре': [('Общак',)],
 'Новосибирск': [('Труновская','труновские')]
}
def group_key(q):
 q=re.sub(r'\b(?:опг|группировка|группировки|фото|архив|архивные|фотографии)\b',' ',q.lower().replace('ё','е'))
 return ' '.join(re.findall(r'[а-яa-z0-9]+',q))
def group_context(q):
 key=group_key(q)
 for city,groups in GROUPS.items():
  for names in groups:
   if key in {group_key(n) for n in names} or key in {group_key(n+' '+city) for n in names}:
    return names[0],city
 return None
def contextual(q):
 group=group_context(q)
 if group:return group[0]+' ОПГ '+group[1]
 return ALIASES.get(group_key(q),q)
def browser_links(q):
 q=contextual(q)
 enc=lambda x:p.quote_plus(x)
 return [('Яндекс Картинки','https://yandex.ru/images/search?text='+enc(q)),('Google Images','https://www.google.com/search?tbm=isch&q='+enc(q)),('VK — публичные публикации','https://www.google.com/search?q='+enc(q+' site:vk.com')),('Telegram — публичные публикации','https://www.google.com/search?q='+enc(q+' site:t.me')),('СМИ','https://www.google.com/search?q='+enc(q+' (site:kommersant.ru OR site:lenta.ru OR site:aif.ru)')),('PastVu','https://www.google.com/search?q='+enc(q+' site:pastvu.com')),('История России в фотографиях','https://russiainphoto.ru/search/?query='+enc(q)),('Яндекс — поиск по VK','https://yandex.ru/search/?text='+enc(q+' site:vk.com')),('Яндекс — российские архивы','https://yandex.ru/search/?text='+enc(q+' (site:russiainphoto.ru OR site:pastvu.com)'))]

def page_images(url):
 from html.parser import HTMLParser
 if p.urlsplit(url).scheme not in ('http','https'):raise ValueError('Нужна ссылка HTTP/HTTPS')
 class Parser(HTMLParser):
  def __init__(self):
   super().__init__(); self.images=[]; self.title=''; self.in_title=False; self.figure=None; self.caption=False; self.caption_text=[]; self.anchor=''
  def handle_starttag(self,tag,attrs):
   a=dict(attrs)
   if tag=='title':self.in_title=True
   if tag=='figure':self.figure=len(self.images);self.caption_text=[]
   if tag=='figcaption' and self.figure is not None:self.caption=True
   if tag=='a':self.anchor=a.get('href','')
   if tag=='meta' and a.get('property','') in ('og:image','og:image:url','og:image:secure_url'):
    self.images.append((a.get('content',''),''))
   if tag in ('img','source'):
    if tag=='source' and a.get('type','').startswith('video/'):return
    alt=a.get('alt','')
    if alt.strip().lower() in ('opera','firefox','chrome','safari','edge'):return
    candidates=[]
    for field in ('data-srcset','data-lazy-srcset','srcset'):
     for item in (a.get(field) or '').split(','):
      bits=item.strip().split()
      if not bits:continue
      try:score=float(bits[-1][:-1])*(1000 if bits[-1].endswith('x') else 1) if len(bits)>1 else 0
      except ValueError:score=0
      candidates.append((score,bits[0]))
    src=a.get('data-original') or a.get('data-lazy-src') or a.get('data-src') or ''
    if candidates:src=max(candidates)[1]
    src=src or a.get('src','')
    linked=tag=='img' and bool(re.search(r'\.(?:jpe?g|png|webp)(?:[?#]|$)',self.anchor,re.I))
    if not linked and not candidates and not any(a.get(k) for k in ('data-original','data-lazy-src','data-src')):
     try:
      if int(a.get('width') or 999)<100 or int(a.get('height') or 999)<100:return
     except ValueError:pass
    if linked:src=self.anchor
    if src:self.images.append((src,alt))
  def handle_endtag(self,tag):
   if tag=='title':self.in_title=False
   if tag=='a':self.anchor=''
   if tag=='figcaption':self.caption=False
   if tag=='figure' and self.figure is not None:
    caption=' '.join(' '.join(self.caption_text).split())
    if caption:
     for i in range(self.figure,len(self.images)):
      src,alt=self.images[i];self.images[i]=(src,caption if not alt else alt+' — '+caption)
    self.figure=None;self.caption=False
  def handle_data(self,data):
   if self.in_title:self.title+=data
   if self.caption:self.caption_text.append(data)
 parser=Parser(); parser.feed(get(url).decode('utf-8',errors='replace'))
 images={}
 for src,alt in parser.images:
  if not src:continue
  src=p.urljoin(url,src)
  if p.urlsplit(src).scheme not in ('http','https'):continue
  if re.search(r'(?:^|[/_.-])(?:logo|avatar|icon|sprite|banner|placeholder|favicon)(?:[/_.-]|$)',p.urlsplit(src).path,re.I):continue
  # A duplicate og:image must not discard the actual image caption.
  alt=alt.strip()
  if src not in images or (alt and len(alt)>len(images[src])):images[src]=alt
 for src,alt in images.items():
  # Page title is context, not a verified image caption.
  yield src,url,'Unknown — проверить права',alt or 'Без подписи (страница: '+parser.title.strip()+')'
def import_page(url,limit,w,h,notify=True):
 try:
  for src,link,lic,title in page_images(url):
   if stop.is_set() or len(seen)>=limit:return
   try:
    data=get(src)
    if len(data)>40*1024*1024:continue
    im=Image.open(io.BytesIO(data)).convert('RGB'); im.thumbnail((1920,1920))
    if im.width<w or im.height<h:continue
    px=list(im.resize((9,8)).convert('L').getdata())
    key=sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8))
    if any((key^k).bit_count()<=4 for k in seen):continue
    seen.add(key); Q.put(('image',(im,src,link,lic,title,url)))
   except (RateLimit,InterruptedError):raise
   except Exception as ex:Q.put(('log',str(ex)))
 except Exception as ex:Q.put(('log',str(ex)))
 finally:
  if notify:Q.put(('done',None))

def import_pages(urls,limit,w,h):
 for url in urls:
  if stop.is_set() or len(seen)>=limit:break
  import_page(url,limit,w,h,notify=False)
 Q.put(('done',{'stopped':stop.is_set()}))

# Rank metadata matches; a score is not a verified identity or date.
def rank_result(row):
 return (has_caption(row[4]), relevance(archive_query(row[5],1980,2009)[0] or row[5],row[4]), min(row[0].width*row[0].height,2000000))

CURATED_PAGES={'Тяп-ляп':('https://kam.business-gazeta.ru/article/617738','https://realnoevremya.ru/articles/175070-fotomarafon-100-letie-tassr-osnovateli-gruppirovki-tyap-lyap-1970-e-gody')}
def curated_pages(s):
 group=group_context(s)
 if not group:return
 for link in CURATED_PAGES.get(group[0],()):
  if cancelled():return
  try:
   for row in page_images(link):
    if has_caption(row[3]) and any(relevance(hint,row[3])>=70 for hint in (group[0],)+GROUP_RESEARCH.get(group[0],())[1:]):yield row
  except InterruptedError:raise
  except Exception as ex:Q.put(('log',f'Тематический источник: {ex}'))

def news(s):
 yield from curated_pages(s)
 yield from yandex_pages(s,('kommersant.ru','aif.ru'))
 yield from public_pages(s,('kommersant.ru','aif.ru','lenta.ru','ria.ru'))

def index_link(link):
 import base64
 from html import unescape
 link=unescape(link.strip())
 parts=p.urlsplit(link)
 if parts.hostname in ('www.bing.com','bing.com') and parts.path.startswith('/ck/'):
  value=p.parse_qs(parts.query).get('u',[''])[0]
  if value.startswith('a1'):
   try:
    value=value[2:]
    link=base64.urlsafe_b64decode(value+'='*(-len(value)%4)).decode('utf-8')
   except (ValueError,UnicodeError):return ''
 return link if p.urlsplit(link).scheme in ('http','https') else ''

bing_blocked=threading.Event()
def bing_html_items(q,domain):
 from html.parser import HTMLParser
 import xml.etree.ElementTree as ET
 class Results(HTMLParser):
  def __init__(self):
   super().__init__();self.heading=False;self.link=None;self.rows=[]
  def handle_starttag(self,tag,attrs):
   if tag=='h2':self.heading=True
   if tag=='a' and self.heading:self.link=[dict(attrs).get('href',''),'']
  def handle_data(self,data):
   if self.link is not None:self.link[1]+=data
  def handle_endtag(self,tag):
   if tag=='a' and self.link is not None:
    self.rows.append(self.link);self.link=None
   if tag=='h2':self.heading=False
 html=get('https://www.bing.com/search?'+p.urlencode({'q':q,'setlang':'ru','cc':'ru'})).decode('utf-8',errors='replace')
 if re.search(r'<title>[^<]*(?:captcha|challenge|verify you are human)',html,re.I):
  bing_blocked.set();Q.put(('log','Bing: требуется проверка; автоматический поиск остановлен'));return []
 parser=Results();parser.feed(html)
 items=[]
 for href,title in parser.rows:
  link=index_link(href)
  host=p.urlsplit(link).hostname or ''
  if not (host==domain or host.endswith('.'+domain)):continue
  item=ET.Element('item')
  ET.SubElement(item,'link').text=link
  ET.SubElement(item,'title').text=title
  items.append(item)
 return items

duck_blocked=threading.Event()
def duck_html_items(q,domain):
 from html.parser import HTMLParser
 import xml.etree.ElementTree as ET
 if duck_blocked.is_set():return []
 class Results(HTMLParser):
  def __init__(self):
   super().__init__();self.link=None;self.rows=[]
  def handle_starttag(self,tag,attrs):
   a=dict(attrs)
   if tag=='a' and 'result__a' in a.get('class','').split():self.link=[a.get('href',''),'']
  def handle_data(self,data):
   if self.link is not None:self.link[1]+=data
  def handle_endtag(self,tag):
   if tag=='a' and self.link is not None:self.rows.append(self.link);self.link=None
 try:
  html=get('https://html.duckduckgo.com/html/?'+p.urlencode({'q':q})).decode('utf-8',errors='replace')
 except InterruptedError:raise
 except Exception as ex:
  duck_blocked.set();Q.put(('log',f'DuckDuckGo: {ex}'));return []
 if re.search(r'anomaly-modal|challenge-form|captcha-container',html,re.I):
  duck_blocked.set();Q.put(('log','DuckDuckGo: требуется проверка; поиск остановлен'));return []
 parser=Results();parser.feed(html)
 items=[]
 for href,title in parser.rows:
  link=p.urljoin('https://html.duckduckgo.com/',href)
  parts=p.urlsplit(link)
  if parts.hostname in ('duckduckgo.com','html.duckduckgo.com','www.duckduckgo.com') and parts.path.startswith('/l/'):
   link=p.parse_qs(parts.query).get('uddg',[''])[0]
  parts=p.urlsplit(link);host=parts.hostname or ''
  if parts.scheme not in ('http','https') or not (host==domain or host.endswith('.'+domain)):continue
  item=ET.Element('item')
  ET.SubElement(item,'link').text=link
  ET.SubElement(item,'title').text=title
  items.append(item)
 Q.put(('log',f'DuckDuckGo {domain}: {len(items)} ссылок'))
 return items

index_attempts=set()
index_attempts_lock=threading.Lock()
def public_pages(s,domains):
 import xml.etree.ElementTree as ET
 from html import unescape
 visited=set()
 for domain in domains:
  if cancelled():return
  q=contextual(s)+' site:'+domain
  with index_attempts_lock:
   if q in index_attempts:continue
   index_attempts.add(q)
  try:
   if bing_blocked.is_set():raise RateLimit('Bing: автоматический поиск приостановлен')
   root=cache_read(page_search_cache,q)
   if root is None:
    root=ET.fromstring(get('https://www.bing.com/search?'+p.urlencode({'q':q,'format':'rss','setlang':'ru','cc':'ru'})))
    cache_write(page_search_cache,q,root,128)
  except InterruptedError:raise
  except Exception as ex:
   Q.put(('log',f'Индекс {domain}: {ex}'));root=ET.Element('rss')
  items=root.findall('.//item')
  allowed=('vk.com','vk.ru') if domain in ('vk.com','vk.ru') else (domain,)
  def relevant_item(item):
   host=p.urlsplit(index_link(item.findtext('link',''))).hostname or ''
   context=unescape(item.findtext('title','')+' '+item.findtext('description',''))
   return any(host==d or host.endswith('.'+d) for d in allowed) and relevance(s,context)>=35
  if not any(relevant_item(item) for item in items):
   try:
    if not bing_blocked.is_set():items=items+bing_html_items(q,domain)
   except InterruptedError:raise
   except Exception as ex:Q.put(('log',f'HTML индекс {domain}: {ex}'))
  wrong=0; unrelated=0; opened=0; images=0
  if not any(relevant_item(item) for item in items):
   items=items+duck_html_items(q,domain)
  for item in items[:30]:
   if cancelled():return
   link=index_link(item.findtext('link',''))
   host=p.urlsplit(link).hostname or ''
   if not any(host==d or host.endswith('.'+d) for d in allowed):
    if wrong<2:Q.put(('log',f'Индекс {domain}: отклонён домен {host or "не определён"}'))
    wrong+=1;continue
   if link in visited:continue
   if opened>=5:break
   context=unescape(item.findtext('title','')+' '+item.findtext('description',''))
   if relevance(s,context)<35:
    unrelated+=1;continue
   visited.add(link);opened+=1
   try:
    for row in page_images(link):
     images+=1;yield row
   except InterruptedError:raise
   except Exception as ex:Q.put(('log',f'Страница {host}: {ex}'))
  Q.put(('log',f'Индекс {domain}: записей {len(items)}, чужой домен {wrong}, нерелевантные {unrelated}, открыто {opened}, изображений {images}'))
yandex_blocked=threading.Event()
def yandex_pages(s,domains):
 if yandex_blocked.is_set():return
 from html.parser import HTMLParser
 class Links(HTMLParser):
  def __init__(self):
   super().__init__();self.links=[]
  def handle_starttag(self,tag,attrs):
   if tag=='a':
    href=dict(attrs).get('href','')
    if href.startswith(('https://','http://')):self.links.append(href)
 for domain in domains:
  if cancelled() or yandex_blocked.is_set():return
  query=contextual(s)+' site:'+domain
  try:
   html=get('https://yandex.ru/search/?'+p.urlencode({'text':query})).decode('utf-8',errors='replace')
   if re.search(r'showcaptcha|smartcaptcha|captcha-container',html,re.I):
    yandex_blocked.set()
    Q.put(('log','Яндекс: требуется проверка в браузере; автоматический поиск остановлен'));return
   parser=Links();parser.feed(html)
   links=list(dict.fromkeys(x for x in parser.links if (p.urlsplit(x).hostname or '')==domain or (p.urlsplit(x).hostname or '').endswith('.'+domain)))
   Q.put(('log',f'Яндекс {domain}: {len(links)} прямых ссылок'))
   for link in links[:5]:
    if cancelled():return
    try:yield from page_images(link)
    except InterruptedError:raise
    except Exception as ex:Q.put(('log',f'Яндекс {domain}: {ex}'))
  except InterruptedError:raise
  except RateLimit as ex:
   Q.put(('log',str(ex)));return
  except Exception as ex:Q.put(('log',f'Яндекс {domain}: {ex}'));return

def vk(s):
 yield from yandex_pages(s,('vk.com','vk.ru'))
 yield from public_pages(s,('vk.com','vk.ru'))

def historical_press(s):
 yield from public_pages(s,('tass.ru','rg.ru','gazeta.ru','realnoevremya.ru','business-gazeta.ru','kazan.aif.ru','mos.ru'))
def telegram(s):
 yield from public_pages(s,('t.me',))
# Research keywords only; names and dates require verification against source captions.
GROUP_RESEARCH={
 'Тяп-ляп': ('1970-е', 'Сергей Антипов', 'Сергей Скрябин', 'Хантимиров'),
 'Хади Такташ': ('1990-е', 'Радик Галиакберов'),
 'Жилка': ('1990-е', 'Хайдар Закиров'),
 'Севастопольские': ('1990-е',),
 'Ореховская': ('1990-е', 'Сергей Тимофеев'),
 'Солнцевская': ('1990-е', 'Сергей Михайлов'),
 'Медведковская': ('1990-е', 'Олег Пылёв'),
 'Тамбовская': ('1990-е', 'Владимир Барсуков'),
 'Малышевская': ('1990-е', 'Александр Малышев'),
 'Уралмаш': ('1990-е', 'Александр Хабаров'),
 'Слоновская': ('1990-е', 'Вячеслав Ермолов'),
 'Цапковская': ('2000-е', 'Сергей Цапок'),
 'Общак': ('1990-е', 'Евгений Васин')
}
def variants(s):
 base=contextual(s)
 group=group_context(s)
 if group:
  name,city=group
  hints=GROUP_RESEARCH.get(name,())
  return list(dict.fromkeys([base,name+' '+city+' архивные фото',s,name+' группировка '+city]+([name+' '+city+' '+hints[0]] if hints else [])+[person+' '+name+' '+city for person in hints[1:]]))
 return list(dict.fromkeys([base,s]))

def social_archives(s):
 yield from public_pages(s,('ok.ru','dzen.ru'))


# Russian archives: direct, public and no account or paid API required.
def archive_query(s,lo,hi):
 q=s.lower().replace('ё','е')
 # A year in the query takes precedence over the general date setting.
 decade=re.search(r'(?<!\d)(?:(19|20)?([0-9]0))[-– ]?(?:е|х|ые|ых)\b',q)
 years=[int(y) for y in re.findall(r'\b(?:18\d{2}|19\d{2}|20[0-2]\d)\b',q)]
 if decade:
  y=int((decade[1] or ('19' if int(decade[2])>=30 else '20'))+decade[2])
  lo,hi=y,y+9
 elif years:lo,hi=min(years),max(years)
 q=re.sub(r'(?<!\d)(?:(?:19|20)?[0-9]0)[-– ]?(?:е|х|ые|ых)\b',' ',q)
 q=re.sub(r'\b(?:18\d{2}|19\d{2}|20[0-2]\d)\b',' ',q)
 q=re.sub(r'\b(?:фото|фотографии|фотография|архив|архивные|архивная|год|годы|годов|года|г)\b',' ',q)
 q=' '.join(re.findall(r'[а-яa-z0-9]+',q))
 return q,lo,hi

def russian_photo(s,lo=1980,hi=2009):
 from html.parser import HTMLParser
 q,lo,hi=archive_query(s,lo,hi)
 if not q or hi<1840 or lo>1999:return
 lo,hi=max(1840,lo),min(1999,hi)
 class Cards(HTMLParser):
  def __init__(self):
   super().__init__(); self.cards=[]; self.card=None
  def handle_starttag(self,tag,attrs):
   a=dict(attrs); cls=a.get('class','').split()
   if tag=='a' and 'b-search-result__item' in cls:self.card={}
   if self.card is not None:
    if tag=='img':self.card['caption']=a.get('alt','')
    if 'b-search-result__item-button' in cls:self.card['id']=a.get('data-id','')
  def handle_endtag(self,tag):
   if tag=='a' and self.card is not None:
    self.cards.append(self.card); self.card=None
 class Detail(HTMLParser):
  def __init__(self):
   super().__init__(); self.src='';self.alt='';self.caption='';self.license=''
  def handle_starttag(self,tag,attrs):
   a=dict(attrs)
   if tag=='img' and 'b-photo__list-big-photo' in a.get('class','').split():self.src=a.get('src','');self.alt=a.get('alt','')
   if tag=='meta' and a.get('property')=='og:description':self.caption=a.get('content','')
   if tag=='a' and p.urlsplit(a.get('href','')).hostname=='creativecommons.org' and re.match(r'^/(licenses|publicdomain)/',p.urlsplit(a['href']).path):self.license=a['href']
 base='https://russiainphoto.ru'
 # Search's first page contains original catalogue IDs (not generic page images).
 search=base+f'/search/years-{lo}-{hi}/?'+p.urlencode({'query':q})
 parser=Cards();parser.feed(get(search).decode('utf-8',errors='replace'))
 Q.put(('log',f'История России в фотографиях: {len(parser.cards)} карточек, {lo}–{hi}'))
 for card in parser.cards[:10]:
  if cancelled():return
  cid=card.get('id','')
  if not re.fullmatch(r'\d+',cid) or not card.get('caption'):continue
  if relevance(q,card['caption'])<35:continue
  link=base+'/photos/'+cid+'/'
  try:
   detail=Detail(); detail.feed(get(link).decode('utf-8',errors='replace'))
   image=p.urlsplit(detail.src)
   if image.scheme!='https' or not (image.hostname or '').endswith('.selcdn.ru') or not image.path.startswith('/thumbnails/photos/'):continue
   caption=detail.caption or card['caption']
   if relevance(q,detail.alt or card['caption'])<35:continue
   yield detail.src,link,detail.license or 'Unknown — проверить права в карточке архива',caption
  except (RateLimit,InterruptedError):raise
  except Exception as ex:Q.put(('log',f'Архив {cid}: {ex}'))

# City-only scenic queries; do not substitute unrelated landscapes for names or events.
CITY_POINTS={'казань':(55.7904,49.1221),'казани':(55.7904,49.1221),'москва':(55.7558,37.6176),'москвы':(55.7558,37.6176),'ленинград':(59.9343,30.3351),'ленинграда':(59.9343,30.3351),'санкт петербург':(59.9343,30.3351),'екатеринбург':(56.8389,60.6057),'свердловск':(56.8389,60.6057),'самара':(53.1959,50.1002),'куйбышев':(53.1959,50.1002),'новосибирск':(55.0084,82.9357),'нижний новгород':(56.3269,44.0059),'горький':(56.3269,44.0059),'ростов на дону':(47.2357,39.7015),'пермь':(58.0105,56.2502),'уфа':(54.7388,55.9721),'волгоград':(48.708,44.5133),'челябинск':(55.1644,61.4368)}
def pastvu_api(method,params):
 d=api('https://api.pastvu.com/api2',{'method':method,'params':json.dumps(params,ensure_ascii=False,separators=(',',':'))})
 if d.get('code'):raise RuntimeError('PastVu: '+str(d.get('code')))
 return d.get('result',{})
def pastvu_row(a,city=''):
 cid=a.get('cid'); file=a.get('file',''); title=a.get('title','')
 if not isinstance(cid,int) or cid<=0 or not re.fullmatch(r'[a-zA-Z0-9/_-]+\.(?:jpg|jpeg|png|webp)',file,re.I) or not title or a.get('type',1)!=1:return
 dates=str(a.get('y') or a.get('year') or '')
 if a.get('year2') and a['year2']!=a.get('year') and not a.get('y'):dates+='–'+str(a['year2'])
 caption=', '.join(x for x in (title,city,dates) if x)
 return ('https://img.pastvu.com/a/'+file,'https://pastvu.com/p/'+str(cid),'Unknown — проверить права и атрибуцию в PastVu',caption)
def pastvu(s,lo=1980,hi=2009):
 q,lo,hi=archive_query(s,lo,hi)
 scenic=re.sub(r'\b(?:город|улицы|улица|виды|вид|центр|панорама|ссср)\b',' ',q)
 city=' '.join(scenic.split())
 if city in CITY_POINTS:
  for skip in (0,30):
   data=pastvu_api('photo.giveNearestPhotos',{'geo':CITY_POINTS[city],'year':lo,'year2':hi,'distance':10000,'type':1,'limit':30,'skip':skip})
   photos=data.get('photos',[])
   for a in photos:
    if cancelled():return
    if not isinstance(a.get('year'),int) or not lo<=a['year']<=hi:continue
    row=pastvu_row(a,'окрестности '+city)
    if row:yield row
   if len(photos)<30:break
  return
 # A precise photo ID can be resolved without downloading arbitrary page images.
 # For other subjects retain the indexed search, but only fetch catalogue records.
 import xml.etree.ElementTree as ET
 query=contextual(s)+' site:pastvu.com'
 root=ET.fromstring(get('https://www.bing.com/search?'+p.urlencode({'q':query,'format':'rss'})))
 ids=set()
 for item in root.findall('.//item')[:15]:
  link=p.urlsplit(item.findtext('link',''))
  match=re.fullmatch(r'/p/(\d+)/?',link.path)
  if link.hostname not in ('pastvu.com','www.pastvu.com') or not match:continue
  cid=int(match[1])
  if cid in ids:continue
  ids.add(cid)
  try:
   a=pastvu_api('photo.giveForPage',{'cid':cid}).get('photo',{})
   row=pastvu_row(a)
   if row and relevance(q or s,row[3])>=35:yield row
  except (RateLimit,InterruptedError):raise
  except Exception as ex:Q.put(('log',str(ex)))
