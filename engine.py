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
class RateLimit(Exception): pass
Q=queue.Queue(); results=[]; seen=set(); stop=threading.Event()
def get(url):
 host=p.urlsplit(url).hostname or ''
 for attempt in range(3):
  delay=max(0, 1.5-(time.monotonic()-last_request[host]))
  if stop.wait(delay):raise InterruptedError('Остановлено')
  last_request[host]=time.monotonic()
  try:
   with u.urlopen(u.Request(url,headers={'User-Agent':'PhotoFinderPersonal/0.3 (personal desktop image research)'}),timeout=30,context=ssl.create_default_context(cafile=certifi.where())) as r:return r.read(40*1024*1024+1)
  except u.HTTPError as e:
   if e.code not in (429,503):raise
   raw=e.headers.get('Retry-After','')
   try: wait=float(raw)
   except ValueError:
    try: wait=(parsedate_to_datetime(raw)-datetime.now(timezone.utc)).total_seconds()
    except Exception: wait=60*(2**attempt)
   wait=max(5,wait)
   if attempt==2 or wait>180:raise RateLimit(f'{host}: HTTP {e.code}; источник приостановлен, повторите позже')
   Q.put(('log',f'{host}: HTTP {e.code}, ожидание {wait:.0f} сек.'))
   if stop.wait(wait):raise InterruptedError('Остановлено')
def api(base,params):
 url=base+'?'+p.urlencode(params)
 cached=api_cache.get(url)
 if cached and time.monotonic()-cached[0]<1800:return cached[1]
 d=json.loads(get(url))
 if 'error' in d:raise RuntimeError(str(d['error']))
 if len(api_cache)>=512:api_cache.pop(next(iter(api_cache)))
 api_cache[url]=(time.monotonic(),d)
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
 # Extract literal names and dated context; never invent identities.
 found=[]
 for sentence in re.split(r'[\n.!?]+',text):
  names=re.findall(r'\b[А-ЯЁ][а-яё]{2,}(?:\s+[А-ЯЁ][а-яё]{2,}){1,2}\b',sentence)
  groups=re.findall(r'«([^»]{3,60})»',sentence)
  years=re.findall(r'\b(?:19[7-9]\d|200\d)\b',sentence)
  groups+=re.findall(r'\b[А-ЯЁ][а-яё]+(?:ская|ское|ские)\s+ОПГ\b',sentence)
  for name in names+groups:
   q=name.strip()
   if q not in found:found.append(q)
  if years and not names and not groups:
   words=re.findall(r'[А-Яа-яЁё]{4,}',sentence)
   if words:
    q=' '.join(words[:5]+years[:1])
    if q not in found:found.append(q)
 return found[:80]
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
def worker(queries,limit,w,h,sources,strict=False,start_year=1980,end_year=2009):
 try:
  blocked=set()
  initial=len(seen)
  for idx,s in enumerate(queries):
   if stop.is_set():return
   quota=initial+((limit-initial)*(idx+1)+len(queries)-1)//len(queries)
   words,query_lo,query_hi=archive_query(s,start_year,end_year)
   for source in sources:
    if source in blocked:continue
    if len(seen)>=quota:break
    source_quota=min(quota,len(seen)+max(1,(quota-len(seen)+len(sources)-sources.index(source)-1)//(len(sources)-sources.index(source))))
    try:
     Q.put(('log',f'{source.__name__}: {s}'))
     from itertools import chain
     from itertools import islice
     for url,link,license,title in islice(chain.from_iterable(source(q,start_year,end_year) if source in (russian_photo,pastvu) else source(q) for q in variants(s)),120):
      if stop.is_set() or len(seen)>=limit:return
      if len(seen)>=source_quota:break
      if not url or p.urlsplit(url).scheme not in ('http','https'):continue
      label=re.sub(r'[_-]+',' ',str(title)).lower()
      if re.search(r'\b(?:кадр из|сериал\w*|кинофильм\w*|постер\w*|нейросеть|ai generated|film still|movie poster|tv series|fan art)\b',label):continue
      if re.search(r'\b(?:coat of arms|constituencies|flag of|map of|maps|postage stamp|postage stamps|banknote|passport|decree|diagram|heraldry|герб\w*|флаг\w*|карт[аы]|марка|почтовые марки|банкнот\w*|указ\w*|схема)\b',label) or p.urlsplit(url).path.lower().endswith(('.svg','.pdf','.gif','.djvu')):continue
      years=[int(y) for y in re.findall(r'\b(?:19\d{2}|20[0-2]\d)\b',label)]
      if strict and (str(title).startswith('Без подписи') or relevance(words or s,title)<70 or (years and not any(query_lo<=y<=query_hi for y in years))):continue
      try:
       data=get(url)
       if len(data)>40*1024*1024:continue
       im=Image.open(io.BytesIO(data)).convert('RGB')
       im.thumbnail((1920,1920))
       if im.width<w or im.height<h:
        Q.put(('log',f'Маленькое изображение: {title} ({im.width}x{im.height})'));continue
       tiny=im.resize((9,8)).convert('L'); px=list(tiny.getdata()); key=sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8))
       if any((key^k).bit_count()<=4 for k in seen):continue
       seen.add(key);Q.put(('image',(im,url,link,license,title,s)))
      except (RateLimit,InterruptedError):raise
      except Exception as e:Q.put(('log',f'Ошибка загрузки {title}: {e}'));continue
    except InterruptedError:return
    except RateLimit as ex:
     blocked.add(source); Q.put(('log',str(ex)))
    except urllib.error.HTTPError as ex:
     if ex.code in (401,403,429):blocked.add(source)
     Q.put(('log',source.__name__+': '+str(ex)))
    except Exception as e:Q.put(('status',source.__name__+': '+str(e)))
 finally:Q.put(('done',None))

# Context aliases for the documentary test corpus; not identity verification.
ALIASES={'тяп-ляп':'Тяп-ляп ОПГ Казань','сергей антипов':'Сергей Антипов Тяп-ляп Казань','хади такташ':'Хади Такташ ОПГ Казань','радик галиакберов':'Радик Галиакберов Раджа ОПГ','сергей тимофеев':'Сергей Тимофеев Сильвестр Ореховская ОПГ'}
def contextual(q):
 return ALIASES.get(q.strip().lower(),q)
def browser_links(q):
 q=contextual(q)
 enc=lambda x:p.quote_plus(x)
 return [('Яндекс Картинки','https://yandex.ru/images/search?text='+enc(q)),('Google Images','https://www.google.com/search?tbm=isch&q='+enc(q)),('VK — публичные публикации','https://www.google.com/search?q='+enc(q+' site:vk.com')),('Telegram — публичные публикации','https://www.google.com/search?q='+enc(q+' site:t.me')),('СМИ','https://www.google.com/search?q='+enc(q+' (site:kommersant.ru OR site:lenta.ru OR site:aif.ru)')),('PastVu','https://www.google.com/search?q='+enc(q+' site:pastvu.com')),('История России в фотографиях','https://russiainphoto.ru/search/?query='+enc(q)),('Яндекс — поиск по VK','https://yandex.ru/search/?text='+enc(q+' site:vk.com')),('Яндекс — российские архивы','https://yandex.ru/search/?text='+enc(q+' (site:russiainphoto.ru OR site:pastvu.com)'))]

def page_images(url):
 from html.parser import HTMLParser
 if p.urlsplit(url).scheme not in ('http','https'):raise ValueError('Нужна ссылка HTTP/HTTPS')
 class Parser(HTMLParser):
  def __init__(self):
   super().__init__(); self.images=[]; self.title=''; self.in_title=False
  def handle_starttag(self,tag,attrs):
   a=dict(attrs)
   if tag=='title':self.in_title=True
   if tag=='meta' and a.get('property','') in ('og:image','og:image:url'):
    self.images.append((a.get('content',''),''))
   if tag=='img':self.images.append((a.get('data-src') or a.get('src',''),a.get('alt','')))
  def handle_endtag(self,tag):
   if tag=='title':self.in_title=False
  def handle_data(self,data):
   if self.in_title:self.title+=data
 parser=Parser(); parser.feed(get(url).decode('utf-8',errors='replace'))
 visited=set()
 for src,alt in parser.images:
  if not src:continue
  src=p.urljoin(url,src)
  if p.urlsplit(src).scheme not in ('http','https') or src in visited:continue
  visited.add(src)
  if re.search(r'(?:^|[/_.-])(?:logo|avatar|icon|sprite|banner|placeholder|favicon)(?:[/_.-]|$)',p.urlsplit(src).path,re.I):continue
  # Page title is context, not a verified image caption.
  yield src,url,'Unknown — проверить права',alt.strip() if alt.strip() else 'Без подписи (страница: '+parser.title.strip()+')'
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
 Q.put(('done',None))

# Rank metadata matches; a score is not a verified identity or date.
def rank_result(row):
 return (not str(row[4]).startswith('Без подписи'), relevance(archive_query(row[5],1980,2009)[0] or row[5],row[4]), min(row[0].width*row[0].height,2000000))

def news(s):
 from html.parser import HTMLParser
 import xml.etree.ElementTree as ET
 q=contextual(s)+' (site:kommersant.ru OR site:aif.ru OR site:lenta.ru OR site:ria.ru)'
 root=ET.fromstring(get('https://www.bing.com/search?'+p.urlencode({'q':q,'format':'rss'})))
 for item in root.findall('.//item')[:12]:
  link=item.findtext('link','')
  title=item.findtext('title','')
  if relevance(s,title)<35:continue
  if p.urlsplit(link).hostname not in ('kommersant.ru','www.kommersant.ru','aif.ru','www.aif.ru','lenta.ru','ria.ru','www.ria.ru'):continue
  try:
   for src,page,lic,caption in page_images(link):
    yield src,page,lic,caption
  except (RateLimit,InterruptedError):raise
  except Exception as ex:Q.put(('log',str(ex)))

def public_pages(s,domains):
 import xml.etree.ElementTree as ET
 q=contextual(s)+' ('+' OR '.join('site:'+d for d in domains)+')'
 cached=page_search_cache.get(q)
 if cached and time.monotonic()-cached[0]<1800:root=cached[1]
 else:
  root=ET.fromstring(get('https://www.bing.com/search?'+p.urlencode({'q':q,'format':'rss'})))
  if len(page_search_cache)>=128:page_search_cache.pop(next(iter(page_search_cache)))
  page_search_cache[q]=(time.monotonic(),root)
 for item in root.findall('.//item')[:15]:
  link=item.findtext('link',''); host=p.urlsplit(link).hostname or ''
  if not any(host==d or host.endswith('.'+d) for d in domains):continue
  if relevance(s,item.findtext('title','')+' '+item.findtext('description',''))<35:continue
  try:
   yield from page_images(link)
  except (RateLimit,InterruptedError):raise
  except Exception as ex:Q.put(('log',str(ex)))
def vk(s):
 yield from public_pages(s,('vk.com','vk.ru'))

def historical_press(s):
 yield from public_pages(s,('tass.ru','rg.ru','gazeta.ru','realnoevremya.ru','business-gazeta.ru','kazan.aif.ru','mos.ru'))
def telegram(s):
 yield from public_pages(s,('t.me',))
def variants(s):
 return list(dict.fromkeys([contextual(s),s]))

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
  if stop.is_set():return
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
 dates=a.get('y') or str(a.get('year',''))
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
    if stop.is_set():return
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
