import tkinter as tk
from tkinter import ttk,filedialog,messagebox
import urllib.request as u, urllib.parse as p,json,threading,queue,os,hashlib,io,csv
from PIL import Image,ImageTk
import time, urllib.error, webbrowser
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from collections import defaultdict
last_request=defaultdict(float)
class RateLimit(Exception): pass
Q=queue.Queue(); results=[]; seen=set(); stop=threading.Event()
def get(url):
 host=p.urlsplit(url).hostname or ''
 for attempt in range(3):
  delay=max(0, 1.5-(time.monotonic()-last_request[host]))
  if stop.wait(delay):raise InterruptedError('Остановлено')
  last_request[host]=time.monotonic()
  try:
   with u.urlopen(u.Request(url,headers={'User-Agent':'PhotoFinderPersonal/0.3 (personal desktop image research)'}),timeout=30) as r:return r.read(40*1024*1024+1)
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
 d=json.loads(get(base+'?'+p.urlencode(params)))
 if 'error' in d:raise RuntimeError(str(d['error']))
 return d
def commons(s):
 d=api('https://commons.wikimedia.org/w/api.php',dict(action='query',generator='search',gsrsearch=s,gsrnamespace=6,gsrlimit=50,prop='imageinfo',iiprop='url|extmetadata|size|mime',iiurlwidth=960,format='json'))
 pages=d.get('query',{}).get('pages',{});Q.put(('log',f'Wikimedia: {len(pages)} результатов API'))
 for x in pages.values():
  a=x.get('imageinfo',[{}])[0]; m=a.get('extmetadata',{});
  if a.get('mime') not in ('image/jpeg','image/png','image/webp','image/tiff'):continue
  yield (a.get('thumburl') or a.get('url'),a.get('descriptionurl'),m.get('LicenseShortName',{}).get('value','Unknown'),x.get('title',''))
def openverse(s):
 for page in range(1,4):
  d=api('https://api.openverse.org/v1/images/',dict(q=s,page_size=20,page=page))
  for a in d.get('results',[]):yield (a.get('url'),a.get('foreign_landing_url'),a.get('license','Unknown'),a.get('title',''))
def loc(s):
 d=api('https://www.loc.gov/photos/',dict(q=s,fo='json',c=50))
 for a in d.get('results',[]):
  urls=a.get('image_url',[])
  if urls:yield (urls[-1],a.get('id'),a.get('rights_advisory','Unknown'),a.get('title',''))
def worker(queries,limit,w,h,sources):
 try:
  for s in queries:
   for source in sources:
    try:
     Q.put(('log',f'{source.__name__}: {s}'))
     for url,link,license,title in source(s):
      if stop.is_set() or len(seen)>=limit:return
      if not url or any(word in title.lower() for word in ('coat of arms','constituencies','flag of','map of','герб','флаг','карта ')) or p.urlsplit(url).path.lower().endswith(('.svg','.pdf','.gif')):continue
      try:
       data=get(url); im=Image.open(io.BytesIO(data)).convert('RGB')
       im.thumbnail((1920,1920))
       if im.width<w or im.height<h:
        Q.put(('log',f'Маленькое изображение: {title} ({im.width}x{im.height})'));continue
       tiny=im.resize((9,8)).convert('L'); px=list(tiny.getdata()); key=sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8))
       if any((key^k).bit_count()<=4 for k in seen):continue
       seen.add(key);Q.put(('image',(im,url,link,license,title,s)))
      except (RateLimit,InterruptedError):raise
      except Exception as e:Q.put(('log',f'Ошибка загрузки {title}: {e}'));continue
    except Exception as e:Q.put(('status',source.__name__+': '+str(e)))
 finally:Q.put(('done',None))
def start():
 try:
  queries=[s.strip() for s in query.get('1.0','end').splitlines() if s.strip()]; n=int(count.get()); w=int(width.get());h=int(height.get()); sources=[f for f,v in choices if v.get()]
  if not queries or not sources or not 1<=n<=500:raise ValueError()
 except ValueError:messagebox.showerror('Ошибка','Введите запрос, выберите источники и количество 1–500.');return
 log.delete('1.0','end');results.clear(); thumbs.clear(); progress['maximum']=n;progress['value']=0;seen.clear();tree.delete(*tree.get_children());stop.clear();go.config(state='disabled');status.set('Поиск…');threading.Thread(target=worker,args=(queries,n,w,h,sources),daemon=True).start()
def poll():
 while not Q.empty():
  kind,val=Q.get()
  if kind=='image':
   results.append(val); thumb=val[0].copy();thumb.thumbnail((100,64)); thumbs.append(ImageTk.PhotoImage(thumb));progress['value']=len(results);tree.insert('', 'end',iid=str(len(results)-1),image=thumbs[-1],values=(val[4],val[3],f'{val[0].width}×{val[0].height}'));status.set(f'Найдено: {len(results)}')
  elif kind in ('status','log'):
   log.insert('end',val+'\n');log.see('end')
   if kind=='status':status.set(val);errors.append(val)
  else:go.config(state='normal');status.set(f'Поиск завершён: {len(results)}. Ошибок источников: {len(errors)}')
 root.after(150,poll)
def preview(e=None):
 if not tree.selection():return
 im=results[int(tree.selection()[0])][0].copy();im.thumbnail((440,320));pic.image=ImageTk.PhotoImage(im);pic.config(image=pic.image)
def save():
 if not results:return
 folder=filedialog.askdirectory();
 if not folder:return
 with open(os.path.join(folder,'sources.csv'),'w',encoding='utf-8-sig',newline='') as f:
  writer=csv.writer(f);writer.writerow(['File','Title','Query','Source','Image URL','License'])
  for i,(im,url,link,lic,title,s) in enumerate(results,1):
   name=f'{i:04d}.jpg';im.save(os.path.join(folder,name),quality=94);writer.writerow([name,title,s,link,url,lic])
 messagebox.showinfo('Готово',f'Сохранено {len(results)} фотографий и sources.csv')
root=tk.Tk();root.title('PhotoFinder Pro 0.4.1');root.geometry('1050x720');errors=[];thumbs=[]
frame=ttk.Frame(root,padding=16);frame.pack(fill='both',expand=True)
ttk.Label(frame,text='PhotoFinder Pro',font=('Arial',24,'bold')).pack(anchor='w');ttk.Label(frame,text='Поисковые запросы — каждый с новой строки').pack(anchor='w');query=tk.Text(frame,height=5);query.pack(fill='x');query.insert('1.0','Kazan')
def paste_query(event=None, replace=False):
 try: value=root.clipboard_get()
 except tk.TclError:
  messagebox.showinfo('Буфер обмена','В буфере обмена нет текста.');return 'break'
 if replace:query.delete('1.0','end')
 elif query.tag_ranges('sel'):query.delete('sel.first','sel.last')
 query.insert('insert',value);query.focus_set();return 'break'
def select_query(event=None):
 query.tag_add('sel','1.0','end-1c');return 'break'
for key in ('<Command-v>','<Control-v>'):query.bind(key,paste_query)
for key in ('<Command-a>','<Control-a>'):query.bind(key,select_query)
clipboard_bar=ttk.Frame(frame);clipboard_bar.pack(fill='x',pady=3)
ttk.Button(clipboard_bar,text='Вставить из буфера',command=paste_query).pack(side='left')
ttk.Button(clipboard_bar,text='Заменить запросы из буфера',command=lambda:paste_query(replace=True)).pack(side='left')
ttk.Button(clipboard_bar,text='Очистить',command=lambda:query.delete('1.0','end')).pack(side='left')
bar=ttk.Frame(frame);bar.pack(fill='x',pady=8)
count=tk.StringVar(value='50');width=tk.StringVar(value='800');height=tk.StringVar(value='450')
for label,var in [('Количество',count),('Мин. ширина',width),('Мин. высота',height)]:ttk.Label(bar,text=label).pack(side='left');ttk.Entry(bar,textvariable=var,width=7).pack(side='left',padx=6)
choices=[];bar=ttk.Frame(frame);bar.pack(fill='x')
for f,label in [(commons,'Wikimedia'),(openverse,'Openverse'),(loc,'Library of Congress')]:
 v=tk.BooleanVar(value=True);choices.append((f,v));ttk.Checkbutton(bar,text=label,variable=v).pack(side='left')
bar=ttk.Frame(frame);bar.pack(fill='x',pady=10);go=ttk.Button(bar,text='Начать поиск',command=lambda:(errors.clear(),start()));go.pack(side='left');ttk.Button(bar,text='Остановить',command=stop.set).pack(side='left');ttk.Button(bar,text='Сохранить все',command=save).pack(side='left')
import updater, sys
update_busy=False
update_queue=queue.Queue()
def update_check(silent=False):
 global update_busy
 if update_busy:return
 update_busy=True
 def task():
  try:update_queue.put(('check',updater.check(),silent))
  except Exception as e:update_queue.put(('error',str(e),silent))
 threading.Thread(target=task,daemon=True).start()
def update_poll():
 global update_busy
 while not update_queue.empty():
  kind,val,silent=update_queue.get();update_busy=False
  if kind=='error':
   if not silent:messagebox.showerror('Обновление',val)
  elif kind=='check':
   if val is None:
    if not silent:messagebox.showinfo('Обновление','Установлена последняя версия.')
   elif str(go['state'])=='disabled':messagebox.showinfo('Обновление','Завершите поиск и нажмите Обновить.')
   elif messagebox.askyesno('Обновление',f"Доступна версия {val['version']}. Сохраните результаты перед обновлением. Установить?"):
    try:
     updater.install(val);root.destroy();os.execv(sys.executable,[sys.executable,os.path.abspath(__file__)])
    except Exception as e:messagebox.showerror('Обновление',str(e))
 root.after(250,update_poll)
ttk.Button(bar,text='Обновить',command=update_check).pack(side='right');root.after(250,update_poll);root.after(1500,lambda:update_check(True));progress=ttk.Progressbar(frame,mode='determinate');progress.pack(fill='x');status=tk.StringVar(value='Готов к поиску');ttk.Label(frame,textvariable=status,wraplength=950).pack(anchor='w');body=ttk.Frame(frame);body.pack(fill='both',expand=True);tree=ttk.Treeview(body,columns=('title','license','size'),show='tree headings');
for k,t,w in [('title','Название',260),('license','Лицензия',100),('size','Размер',100)]:tree.heading(k,text=t);tree.column(k,width=w)
tree.heading('#0',text='Фото');tree.column('#0',width=110,stretch=False);ttk.Style().configure('Treeview',rowheight=70);scroll=ttk.Scrollbar(body,orient='vertical',command=tree.yview);scroll.pack(side='left',fill='y');tree.configure(yscrollcommand=scroll.set);tree.pack(side='left',fill='both',expand=True);pic=ttk.Label(body);pic.pack(side='right');tree.bind('<<TreeviewSelect>>',preview);log=tk.Text(frame,height=9,wrap='word');log.pack(fill='x',pady=8);root.after(150,poll);root.mainloop()
