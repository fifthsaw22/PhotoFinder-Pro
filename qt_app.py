import sys, threading, csv, io, zipfile, xml.etree.ElementTree as ET
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QSize, QUrl, QPropertyAnimation, QEasingCurve
from PySide6.QtGui import QPixmap, QIcon, QKeySequence, QAction, QDesktopServices
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPlainTextEdit,QPushButton,QCheckBox,QSpinBox,QListWidget,QListWidgetItem,QFileDialog,QMessageBox,QProgressBar,QAbstractItemView,QDialog,QScrollArea,QComboBox,QInputDialog,QToolButton,QMenu,QSizePolicy,QGraphicsOpacityEffect)
import engine as e
import qt_updater as updater
import queue, subprocess
import remote_agent as remote

class Window(QMainWindow):
 def __init__(self):
  super().__init__()
  self.setWindowTitle('PhotoFinder Pro 0.12.0'); self.resize(1280,850); self.setMinimumSize(900,600)
  self.results=[]; self.running=False; self.chat_id=None; self.chat_name=None
  self.chat_dir=Path.home()/'Library/Application Support/PhotoFinder Pro/chats'; self.chat_dir.mkdir(parents=True,exist_ok=True)
  self.remote_shutdown=threading.Event(); self.remote_events=queue.Queue(); self.remote_job=None; self.remote_pending=False
  base=QWidget(); self.setCentralWidget(base); layout=QHBoxLayout(base); layout.setContentsMargins(0,0,0,0); layout.setSpacing(0)
  sidebar=QWidget(); sidebar.setObjectName('sidebar'); sidebar.setMinimumWidth(0); sidebar.setMaximumWidth(250); self.sidebar=sidebar; self.sidebar_animation=QPropertyAnimation(sidebar,b'maximumWidth',self); self.sidebar_animation.setDuration(220); self.sidebar_animation.setEasingCurve(QEasingCurve.Type.InOutCubic); layout.addWidget(sidebar); side=QVBoxLayout(sidebar); side.setContentsMargins(14,18,14,18); side.setSpacing(7)
  brand=QLabel('PhotoFinder Pro'); brand.setStyleSheet('font-size:21px;font-weight:700'); side.addWidget(brand)
  side.addWidget(QLabel('Архивный поиск'))
  side.addSpacing(12)
  self.sources=[]
  for fn,name in [(e.russian_photo,'История России в фотографиях'),(e.pastvu,'PastVu'),(e.news,'СМИ'),(e.historical_press,'Региональные СМИ'),(e.vk,'VK (открытый поиск)'),(e.telegram,'Telegram'),(e.social_archives,'OK / Дзен'),(e.commons,'Wikimedia'),(e.openverse,'Openverse'),(e.loc,'Library of Congress'),(e.archive,'Internet Archive (тест)')]:
   c=QCheckBox(name); c.setChecked(True); c.hide(); self.sources.append((fn,c))
  settings=QWidget(); settings_layout=QVBoxLayout(settings); settings_layout.setContentsMargins(0,0,0,0); settings_layout.setSpacing(7)
  self.settings_dialog=QDialog(self); self.settings_dialog.setWindowTitle('Настройки PhotoFinder'); self.settings_dialog.resize(420,480); settings_box=QVBoxLayout(self.settings_dialog); settings_box.addWidget(settings)
  source_dialog=QDialog(self); source_dialog.setWindowTitle('Источники поиска'); source_layout=QVBoxLayout(source_dialog)
  for fn,box in self.sources:source_layout.addWidget(box); box.show()
  source_button=QPushButton('Источники поиска…'); source_button.clicked.connect(source_dialog.exec); settings_box.addWidget(source_button)
  settings_toggle=QPushButton('⚙  Настройки'); settings_toggle.clicked.connect(self.settings_dialog.show); 
  self.fields=[]
  for name,value,maximum in [('Количество',50,500),('Мин. ширина',600,1920),('Мин. высота',400,1920)]:
   settings_layout.addWidget(QLabel(name)); s=QSpinBox(); s.setRange(1,maximum); s.setValue(value); settings_layout.addWidget(s); self.fields.append(s)
  self.strict=QCheckBox('Строгий поиск по подписи'); settings_layout.addWidget(self.strict)
  self.years=[]
  for label,value in [('Год от',1980),('Год до',2009)]:
   settings_layout.addWidget(QLabel(label)); spin=QSpinBox(); spin.setRange(1900,2026); spin.setValue(value); settings_layout.addWidget(spin); self.years.append(spin)
  self.remote_status=QLabel('● Удалённый доступ выключен'); self.remote_status.setWordWrap(True); 
  self.remote_btn=QPushButton('Включить удалённый доступ'); self.remote_btn.clicked.connect(self.toggle_remote); settings_box.addWidget(self.remote_btn)
  self.update_events=queue.Queue(); self.update_button=QPushButton('Обновить'); self.update_button.clicked.connect(self.check_update); settings_box.addWidget(self.update_button)
  for label,fn in [('Открыть проект',self.open_project),('Удалённые фотографии',self.open_remote_folder)]:
   btn=QPushButton(label); btn.clicked.connect(fn); side.addWidget(btn)
  new_search=QPushButton('＋  Новый чат'); new_search.clicked.connect(self.clear_search); side.insertWidget(2,new_search)
  side.addSpacing(10); side.addWidget(QLabel('Чаты'))
  self.history_list=QListWidget(); self.history_list.setObjectName('history'); side.addWidget(self.history_list,1)
  self.history_list.itemClicked.connect(self.open_chat)
  self.history_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); self.history_list.customContextMenuRequested.connect(self.chat_menu)
  footer=QHBoxLayout(); side.addLayout(footer); settings_toggle.setText('⚙'); settings_toggle.setToolTip('Настройки и обновления'); settings_toggle.setFixedSize(34,34); footer.addWidget(settings_toggle); self.remote_status.setText('● Offline'); footer.addWidget(self.remote_status,1)
  workspace=QWidget(); layout.addWidget(workspace,1); main=QVBoxLayout(workspace); main.setContentsMargins(26,18,26,18); main.setSpacing(10)
  header=QHBoxLayout(); main.addLayout(header)
  toggle=QPushButton('☰'); toggle.setToolTip('Показать или скрыть боковую панель'); toggle.clicked.connect(self.toggle_sidebar); header.addWidget(toggle); header.addWidget(QLabel('PhotoFinder Pro')); header.addStretch()
  self.query=QPlainTextEdit(); self.query.setPlaceholderText('Какие фотографии найти? Каждый запрос с новой строки'); self.query.setFixedHeight(64)
  tools_panel=QWidget(); tools_layout=QVBoxLayout(tools_panel); tools_layout.setContentsMargins(0,0,0,0)
  tools_toggle=QPushButton('＋'); tools_toggle.setCheckable(True); tools_toggle.toggled.connect(tools_panel.setVisible); tools_panel.hide()
  scriptbar=QHBoxLayout(); tools_layout.addLayout(scriptbar)
  for label,fn in [('Загрузить сценарий',self.load_script),('Извлечь запросы из текста',self.extract_script),('Отчёт по пробелам',self.gaps)]:
   btn=QPushButton(label); btn.clicked.connect(fn); scriptbar.addWidget(btn)
  browser_button=QPushButton('Поиск в Яндексе и других источниках'); browser_button.clicked.connect(self.research); tools_layout.addWidget(browser_button)
  self.import_button=QPushButton('Импорт фото по ссылке'); self.import_button.clicked.connect(self.import_link); tools_layout.addWidget(self.import_button)
  bar=QHBoxLayout()
  self.go=QPushButton('↑'); self.go.setObjectName('primary'); self.go.setToolTip('Начать поиск'); self.go.setFixedSize(38,38); self.go.clicked.connect(self.search); bar.addWidget(self.go)
  stop=QPushButton('Остановить'); stop.clicked.connect(self.stop_search); bar.addWidget(stop); self.stop_button=stop
  save=QPushButton('↓ Выбранные'); save.clicked.connect(lambda:self.save(False)); bar.addWidget(save)
  allsave=QPushButton('↓ Все'); allsave.clicked.connect(lambda:self.save(True)); bar.addWidget(allsave)
  self.clear_button=QPushButton('Новый поиск'); self.clear_button.clicked.connect(self.clear_search); bar.addWidget(self.clear_button)
  self.progress=QProgressBar(); main.addWidget(self.progress); self.progress.hide()
  gallery_bar=QHBoxLayout(); main.addLayout(gallery_bar)
  self.status=QLabel('Готов к поиску'); gallery_bar.addWidget(self.status); gallery_bar.addStretch(); self.result_controls=[save,allsave]
  for label,mode in [('Сетка',QListWidget.ViewMode.IconMode),('Список',QListWidget.ViewMode.ListMode)]:
   btn=QPushButton(label); btn.clicked.connect(lambda checked=False,m=mode:self.gallery_mode(m)); gallery_bar.addWidget(btn); self.result_controls.append(btn)
  self.gallery=QListWidget(); self.gallery.setViewMode(QListWidget.ViewMode.IconMode); self.gallery.setResizeMode(QListWidget.ResizeMode.Adjust); self.gallery.setMovement(QListWidget.Movement.Static); self.gallery.setIconSize(QSize(240,160)); self.gallery.setGridSize(QSize(260,205)); self.gallery.setSpacing(6); self.gallery.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection); self.gallery.setWordWrap(True); main.addWidget(self.gallery,1); self.gallery.itemDoubleClicked.connect(self.preview)
  self.welcome=QLabel('Какие фотографии найдём сегодня?'); self.welcome.setAlignment(Qt.AlignmentFlag.AlignCenter); self.welcome.setStyleSheet('font-size:25px;font-weight:600;color:#dedede'); main.insertWidget(main.indexOf(self.gallery),self.welcome,1)
  self.gallery.hide(); self.gallery.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel); self.history_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel); self._active_view=None
  composer=QWidget(); composer.setObjectName('composer'); compose=QVBoxLayout(composer); compose.setContentsMargins(12,10,12,10); compose.addWidget(self.query); compose.addWidget(tools_panel); bar.removeWidget(self.go); bar.removeWidget(self.clear_button); self.clear_button.hide(); bar.insertWidget(0,tools_toggle); bar.addStretch(); bar.addWidget(self.go); compose.addLayout(bar); composer.setMaximumWidth(820); composer.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred); composer_row=QHBoxLayout(); composer_row.addStretch(1); composer_row.addWidget(composer,8); composer_row.addStretch(1); main.addLayout(composer_row)
  self.log=QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(95); main.addWidget(self.log); self.log.hide()
  view=self.menuBar().addMenu('Вид'); logs=QAction('Журнал поиска',self); logs.setCheckable(True); logs.toggled.connect(self.log.setVisible); view.addAction(logs)
  menu=self.menuBar().addMenu('Правка')
  for name,method,key in [('Копировать','copy',QKeySequence.StandardKey.Copy),('Вставить','paste',QKeySequence.StandardKey.Paste),('Вырезать','cut',QKeySequence.StandardKey.Cut),('Выделить всё','selectAll',QKeySequence.StandardKey.SelectAll),('Отменить','undo',QKeySequence.StandardKey.Undo)]:
   act=QAction(name,self); act.setShortcut(QKeySequence(key)); act.triggered.connect(lambda checked=False,m=method:self.edit(m)); menu.addAction(act)
  history_action=QAction('История запросов',self); history_action.triggered.connect(self.history); view.addAction(history_action)
  projects=self.menuBar().addMenu('Проект')
  for label,fn in [('Сохранить проект',self.save_project),('Открыть проект',self.open_project)]:
   act=QAction(label,self); act.triggered.connect(fn); projects.addAction(act)
  remote_menu=self.menuBar().addMenu('Удалённое управление')
  remote_action=QAction('Подключить GitHub Remote',self); remote_action.triggered.connect(self.enable_remote); remote_menu.addAction(remote_action)
  off=QAction('Выключить удалённый доступ',self); off.triggered.connect(self.disable_remote); remote_menu.addAction(off)
  self.awake_process=None
  self.awake_toggle=QCheckBox('Не усыплять Mac'); settings_box.addWidget(self.awake_toggle)
  self.awake_toggle.toggled.connect(self.sync_awake)
  self.remote_auto=QCheckBox('Подключаться при запуске'); settings_box.addWidget(self.remote_auto)
  from PySide6.QtCore import QSettings
  self.preferences=QSettings('PhotoFinder','PhotoFinder Pro');
  for fn,checkbox in self.sources:
   key='source/'+fn.__name__; checkbox.setChecked(self.preferences.value(key,True,type=bool)); checkbox.toggled.connect(lambda checked,k=key:self.preferences.setValue(k,checked))
  self.remote_auto.setChecked(self.preferences.value('remote_auto',False,type=bool)); self.remote_auto.toggled.connect(lambda checked:self.preferences.setValue('remote_auto',checked))
  self.awake_toggle.setChecked(self.preferences.value('remote_awake',False,type=bool)); self.awake_toggle.toggled.connect(lambda checked:self.preferences.setValue('remote_awake',checked))
  theme=QComboBox(); theme.addItems(['Тёмная','Светлая','Системная']); theme.setCurrentIndex(self.preferences.value('theme',0,type=int)); settings_box.addWidget(QLabel('Оформление')); settings_box.addWidget(theme)
  theme.currentIndexChanged.connect(self.apply_theme); self.apply_theme(theme.currentIndex())
  if self.remote_auto.isChecked(): QTimer.singleShot(500,self.enable_remote)
  self.timer=QTimer(self); self.timer.timeout.connect(self.poll); self.timer.start(100); self.query.setFocus(); self.refresh_history()
 def toggle_sidebar(self):
  a=self.sidebar_animation; a.stop(); width=self.sidebar.maximumWidth(); target=0 if getattr(self,'sidebar_open',True) else 250; self.sidebar_open=bool(target); a.setStartValue(width); a.setEndValue(target); a.start()
 def transition_view(self,active):
  if self._active_view==active:return
  self._active_view=active
  self.welcome.setVisible(not active); self.gallery.setVisible(active)
  widget=self.gallery if active else self.welcome
  if getattr(self,'view_animation',None):
   self.view_animation.stop(); self.view_animation.deleteLater()
  for old in (self.gallery,self.welcome):old.setGraphicsEffect(None)
  effect=QGraphicsOpacityEffect(widget); widget.setGraphicsEffect(effect); effect.setOpacity(0.35)
  a=QPropertyAnimation(effect,b'opacity',self); a.setDuration(180); a.setStartValue(0.35); a.setEndValue(1.0); a.setEasingCurve(QEasingCurve.Type.OutCubic); self.view_animation=a
  a.finished.connect(lambda:widget.setGraphicsEffect(None)); a.start()
 def apply_theme(self,index):
  self.preferences.setValue('theme',index)
  app=QApplication.instance(); app.setStyleSheet(DARK_STYLE if index==0 else LIGHT_STYLE if index==1 else '')
  self.welcome.setStyleSheet('font-size:28px;font-weight:600');
 def refresh_history(self):
  import json
  self.history_list.clear()
  for path in sorted(self.chat_dir.glob('*.pfp'),key=lambda p:p.stat().st_mtime,reverse=True):
   try:
    with zipfile.ZipFile(path) as z:data=json.loads(z.read('project.json'))
    item=QListWidgetItem(data.get('name','Чат')+' · '+str(len(data['rows']))+' фото')
    item.setData(Qt.ItemDataRole.UserRole,path.stem); self.history_list.addItem(item)
    if path.stem==self.chat_id:self.history_list.setCurrentItem(item)
   except Exception as ex:self.log.appendPlainText(str(ex))
 def persist_chat(self):
  import json,os,tempfile,uuid
  query=self.query.toPlainText()
  if not self.chat_id and not (query.strip() or self.results):return True
  if not self.chat_id:self.chat_id=uuid.uuid4().hex; self.chat_name=(query.strip().splitlines() or ['Новый чат'])[0][:80]
  tmp=None
  try:
   fd,tmp=tempfile.mkstemp(dir=self.chat_dir); os.close(fd)
   with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_STORED) as z:
    rows=[]
    for i,(im,url,link,lic,title,q) in enumerate(self.results):
     buf=io.BytesIO(); im.save(buf,format='PNG'); z.writestr(f'images/{i}.png',buf.getvalue()); rows.append([url,link,lic,title,q])
    z.writestr('project.json',json.dumps({'version':1,'name':self.chat_name,'query':query,'queries':getattr(self,'last_queries',[]),'rows':rows},ensure_ascii=False))
   os.replace(tmp,self.chat_dir/(self.chat_id+'.pfp')); tmp=None
   self.refresh_history(); return True
  except Exception as ex:
   QMessageBox.warning(self,'Сохранение чата',str(ex)); return False
  finally:
   if tmp and os.path.exists(tmp):os.unlink(tmp)
 def open_chat(self,item):
  if self.running or not self.go.isEnabled():return
  ident=item.data(Qt.ItemDataRole.UserRole)
  if ident==self.chat_id:return
  if not self.persist_chat():return
  import json
  from PIL import Image
  try:
   with zipfile.ZipFile(self.chat_dir/(ident+'.pfp')) as z:
    data=json.loads(z.read('project.json'))
    rows=[(Image.open(io.BytesIO(z.read(f'images/{i}.png'))).convert('RGB'),*row) for i,row in enumerate(data['rows'])]
   self.chat_id=ident; self.chat_name=data['name']; self.results.clear(); self.gallery.clear(); e.seen.clear()
   self.query.setPlainText(data['query']); self.last_queries=data['queries']
   for row in rows:
    px=list(row[0].resize((9,8)).convert('L').getdata()); e.seen.add(sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8)))
    e.Q.put(('image',row))
   self.running=True; self.go.setEnabled(False); e.Q.put(('done',None))
  except Exception as ex:QMessageBox.warning(self,'Чат',str(ex))
 def chat_menu(self,pos):
  if self.running or not self.go.isEnabled():return
  item=self.history_list.itemAt(pos)
  if not item:return
  ident=item.data(Qt.ItemDataRole.UserRole)
  menu=QMenu(self); rename=menu.addAction('Переименовать'); delete=menu.addAction('Удалить'); action=menu.exec(self.history_list.mapToGlobal(pos))
  if action==rename:
   if ident==self.chat_id:
    name,ok=QInputDialog.getText(self,'Чат','Название:',text=self.chat_name or '')
    if ok and name.strip():self.chat_name=name.strip()[:80]; self.persist_chat()
   else:
    import json,os,tempfile
    path=self.chat_dir/(ident+'.pfp'); tmp=None
    try:
     with zipfile.ZipFile(path) as old:
      data=json.loads(old.read('project.json'))
      name,ok=QInputDialog.getText(self,'Чат','Название:',text=data.get('name',''))
      if not ok or not name.strip():return
      data['name']=name.strip()[:80]
      fd,tmp=tempfile.mkstemp(dir=self.chat_dir); os.close(fd)
      with zipfile.ZipFile(tmp,'w') as new:
       for entry in old.infolist():
        if entry.filename!='project.json':new.writestr(entry,old.read(entry))
       new.writestr('project.json',json.dumps(data,ensure_ascii=False))
     os.replace(tmp,path); tmp=None; self.refresh_history()
    except Exception as ex:QMessageBox.warning(self,'Чат',str(ex))
    finally:
     if tmp and os.path.exists(tmp):os.unlink(tmp)
  elif action==delete and QMessageBox.question(self,'Удалить чат','Удалить чат и его локальную галерею? Экспортированные файлы останутся.')==QMessageBox.StandardButton.Yes:
   try:
    (self.chat_dir/(ident+'.pfp')).unlink()
    if ident==self.chat_id:
     self.chat_id=None; self.chat_name=None; self.results.clear(); self.gallery.clear(); self.query.clear(); self.last_queries=[]; e.seen.clear()
    self.refresh_history()
   except OSError as ex:QMessageBox.warning(self,'Чат',str(ex))
 def gallery_mode(self,mode):
  self.gallery.setViewMode(mode); self.gallery.setGridSize(QSize(260,205) if mode==QListWidget.ViewMode.IconMode else QSize()); self.gallery.setIconSize(QSize(240,160) if mode==QListWidget.ViewMode.IconMode else QSize(100,70))
 def open_remote_folder(self):
  folder=Path.home()/'Pictures'/'PhotoFinder Remote'; folder.mkdir(parents=True,exist_ok=True); QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
 def save_project(self):
  if self.running:return
  import json, os, tempfile
  name,_=QFileDialog.getSaveFileName(self,'Сохранить проект','project.pfp','PhotoFinder (*.pfp)')
  if not name:return
  if not name.endswith('.pfp'):name+='.pfp'
  tmp=None
  try:
   fd,tmp=tempfile.mkstemp(dir=str(Path(name).parent)); os.close(fd)
   with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_DEFLATED) as z:
    rows=[]
    for i,(im,url,link,lic,title,q) in enumerate(self.results):
     buf=io.BytesIO(); im.save(buf,format='PNG'); z.writestr(f'images/{i}.png',buf.getvalue()); rows.append([url,link,lic,title,q])
    z.writestr('project.json',json.dumps({'version':1,'query':self.query.toPlainText(),'queries':getattr(self,'last_queries',[]),'rows':rows},ensure_ascii=False))
   os.replace(tmp,name); tmp=None
   self.status.setText('Проект сохранён')
  except Exception as ex:QMessageBox.warning(self,'Проект',str(ex))
  finally:
   if tmp and os.path.exists(tmp):os.unlink(tmp)
 def open_project(self):
  if self.running or not self.go.isEnabled():return
  import json
  from PIL import Image
  name,_=QFileDialog.getOpenFileName(self,'Открыть проект','','PhotoFinder (*.pfp)')
  if not name:return
  if not self.persist_chat():return
  try:
   with zipfile.ZipFile(name) as z:
    if z.getinfo('project.json').file_size>5000000:raise ValueError('Слишком большой проект')
    data=json.loads(z.read('project.json')); rows=[]
    if data['version']!=1 or len(data['rows'])>1000:raise ValueError('Неподдерживаемый проект')
    for i,row in enumerate(data['rows']):
     key=f'images/{i}.png'
     if z.getinfo(key).file_size>40000000:raise ValueError('Слишком большое изображение')
     im=Image.open(io.BytesIO(z.read(key)))
     if im.width*im.height>16000000:raise ValueError('Слишком большое изображение')
     rows.append((im.convert('RGB'),*row))
   self.chat_id=None; self.chat_name=None; self.results.clear(); self.gallery.clear(); e.seen.clear(); self.query.setPlainText(data['query']); self.last_queries=data['queries']
   for row in rows:
    px=list(row[0].resize((9,8)).convert('L').getdata()); e.seen.add(sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8)))
    e.Q.put(('image',row))
   self.running=True; self.go.setEnabled(False); e.Q.put(('done',None)); self.progress.setRange(0,max(1,len(rows)))
  except Exception as ex:QMessageBox.warning(self,'Проект',str(ex))
 def history(self):
  if self.running:return
  import json
  try: rows=json.loads((Path.home()/'Library/Application Support/PhotoFinder Pro/history.json').read_text())
  except Exception:rows=[]
  if not rows:return
  labels=[' | '.join(x) for x in rows]; value,ok=QInputDialog.getItem(self,'История','Запрос:',labels,0,False)
  if ok:self.query.setPlainText('\n'.join(rows[labels.index(value)]))
 def sync_awake(self,*args):
  if self.awake_toggle.isChecked() and getattr(self,'remote_enabled',False):
   if self.awake_process is None or self.awake_process.poll() is not None:
    import os
    self.awake_process=subprocess.Popen(['/usr/bin/caffeinate','-i','-w',str(os.getpid())])
  elif self.awake_process is not None:
   self.awake_process.terminate(); self.awake_process=None
 def toggle_remote(self):
  if getattr(self,'remote_enabled',False):self.disable_remote()
  else:self.enable_remote()
 def disable_remote(self):
  self.remote_enabled=False; self.remote_shutdown.set(); self.remote_pending=False
  self.remote_auto.setChecked(False); self.sync_awake()
  self.remote_status.setText('● Offline'); self.remote_status.setStyleSheet(''); self.remote_btn.setText('Включить удалённый доступ')
 def enable_remote(self):
  token=remote.keychain_token()
  if not token:
   QMessageBox.information(self,'Удалённое управление','Сначала добавь токен GitHub в Связку ключей macOS. Нужен fine-grained token только для PhotoFinder-Remote: Issues Read/Write, Metadata Read. Пароль и токен сюда вводить не нужно.')
   return
  if getattr(self,'remote_enabled',False):
   QMessageBox.information(self,'Удалённое управление','Приём заданий уже включён.')
   return
  self.remote_enabled=True
  self.sync_awake()
  self.remote_shutdown=threading.Event()
  shutdown=self.remote_shutdown
  def on_job(issue,job):
   if shutdown.is_set() or not self.remote_enabled or self.remote_job is not None or self.running or self.remote_pending or not self.go.isEnabled():return False
   self.remote_pending=True
   self.remote_events.put(('start',issue,job,shutdown))
   return True
  threading.Thread(target=remote.run_loop,args=(on_job,lambda m:self.remote_events.put(('notice',m)),self.remote_shutdown),daemon=True).start()
  self.remote_btn.setText('Выключить удалённый доступ'); self.remote_status.setText('● Online'); self.remote_status.setStyleSheet('color:#55c99a')
  self.status.setText('Удалённое управление включено')
 def remote_poll(self):
  while not self.remote_events.empty():
   item=self.remote_events.get()
   if item[0]=='notice':self.log.appendPlainText(item[1]);continue
   if item[0]=='start':
    _,issue,job,shutdown=item
    if shutdown.is_set() or not getattr(self,'remote_enabled',False):continue
    if self.running or self.remote_job is not None or not self.go.isEnabled():
     self.remote_pending=False;continue
    self.remote_pending=False
    self.remote_job=(issue['number'],job)
    if not self.persist_chat():self.remote_job=None;continue
    self.chat_id=None; self.chat_name=None; self.results.clear(); self.gallery.clear(); self.last_queries=[]; e.seen.clear()
    self.query.setPlainText('\n'.join(job['queries']))
    self.fields[0].setValue(job['limit']); self.fields[1].setValue(job['min_width']); self.fields[2].setValue(job['min_height'])
    self.strict.setChecked(job['strict']); self.years[0].setValue(job['year_from']); self.years[1].setValue(job['year_to'])
    self.search()
 def remote_complete(self,stopped=False):
  if self.remote_job is None:return
  number,job=self.remote_job
  self.remote_job=None
  rows=list(self.results)
  def task():
   try:
    import json
    from datetime import datetime
    dest=Path.home()/'Pictures'/'PhotoFinder Remote'/('job-'+str(number))
    dest.mkdir(parents=True,exist_ok=True)
    with (dest/'sources.csv').open('w',encoding='utf-8-sig',newline='') as f:
     writer=csv.writer(f); writer.writerow(['File','Title','Query','Source','Image URL','License'])
     for i,(im,url,link,lic,title,q) in enumerate(rows,1):
      name=f'{i:04d}.jpg'; im.save(dest/name,quality=94); writer.writerow([name,title,q,link,url,lic])
    token=remote.keychain_token()
    if token:
     remote.post_comment(token,number,('PhotoFinder: поиск остановлен пользователем. ' if stopped else 'PhotoFinder: поиск завершён. ')+'Найдено фотографий: '+str(len(rows))+'. Сохранено локально: ~/Pictures/PhotoFinder Remote/job-'+str(number)+'. Проверь подлинность и права использования перед публикацией.')
     remote.close_issue(token,number)
   except Exception as ex:
    self.remote_events.put(('notice','Не удалось сохранить удалённое задание: '+str(ex)))
  threading.Thread(target=task,daemon=True).start()
 def check_update(self):
  if self.running:
   QMessageBox.warning(self,'Обновление','Сначала завершите поиск.');return
  if self.results and QMessageBox.question(self,'Обновление','Сохраните нужные фотографии перед обновлением. Продолжить?')!=QMessageBox.StandardButton.Yes:return
  self.update_button.setEnabled(False)
  self.update_button.setText('Проверка обновлений…')
  self.go.setEnabled(False)
  def task():
   try:self.update_events.put(('check',updater.check()))
   except Exception as ex:self.update_events.put(('error',str(ex)))
  threading.Thread(target=task,daemon=True).start()
 def update_poll(self):
  while not self.update_events.empty():
   kind,val=self.update_events.get()
   if kind=='status':self.status.setText(val);self.update_button.setText(val);continue
   if kind=='check' and val:
    if QMessageBox.question(self,'Обновление','Доступна версия '+val['version']+'. Собрать и установить обновление?')==QMessageBox.StandardButton.Yes:
     def task(m=val):
      try:self.update_events.put(('ready',updater.install(m,lambda msg:self.update_events.put(('status',msg)))))
      except Exception as ex:self.update_events.put(('error',str(ex)))
     threading.Thread(target=task,daemon=True).start();continue
   elif kind=='check':QMessageBox.information(self,'Обновление','Установлена последняя версия.')
   elif kind=='error':QMessageBox.warning(self,'Обновление',val+'\nСтарая версия сохранена.')
   elif kind=='ready':
    try:
     updater.activate(val)
    except Exception as ex:
     QMessageBox.warning(self,'Обновление','Не удалось открыть новую версию: '+str(ex))
    else:
     self.close(); QApplication.quit(); return
   self.update_button.setEnabled(True)
   self.update_button.setText('Обновить')
   self.go.setEnabled(True)
 def edit(self,method):
  w=QApplication.focusWidget()
  if w and hasattr(w,method):getattr(w,method)()
 def load_script(self):
  if self.running:return
  name,_=QFileDialog.getOpenFileName(self,'Сценарий','','Сценарии (*.txt *.docx)')
  if not name:return
  try:
   if name.lower().endswith('.docx'):
    with zipfile.ZipFile(name) as z:
     root=ET.fromstring(z.read('word/document.xml'))
    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    text='\n'.join(''.join(t.text or '' for t in p.findall('.//w:t',ns)) for p in root.findall('.//w:p',ns))
   else:text=Path(name).read_text(encoding='utf-8-sig')
   self.query.setPlainText(text)
   self.extract_script()
  except Exception as ex:QMessageBox.warning(self,'Сценарий',str(ex))
 def extract_script(self):
  if self.running:return
  queries=e.script_queries(self.query.toPlainText())
  if not queries:QMessageBox.information(self,'Сценарий','Не удалось выделить имена или даты. Введите запросы вручную.');return
  self.query.setPlainText('\n'.join(queries))
  self.status.setText(f'Извлечено запросов: {len(queries)}. Проверьте перед поиском.')
 def gaps(self):
  if self.running:return
  queries=getattr(self,'last_queries',[])
  if not queries:QMessageBox.information(self,'Отчёт','Сначала выполните поиск.');return
  counts={q:0 for q in queries}
  for row in self.results:counts[row[5]]=counts.get(row[5],0)+1
  name,_=QFileDialog.getSaveFileName(self,'Сохранить отчёт','missing.txt','Text (*.txt)')
  if not name:return
  lines=['Непроверенные результаты поиска. Промпты — только реконструкции, не архив.','']
  for q,n in counts.items():
   lines.append(f'{q}: {n} фото')
   if not n:lines.append('YouGen (проверьте сцену): Историческая реконструкция, '+ ' '.join(q.split()[:7]))
  try:Path(name).write_text('\n'.join(lines),encoding='utf-8')
  except Exception as ex:QMessageBox.warning(self,'Отчёт',str(ex))
 def import_link(self):
  if self.running or not self.go.isEnabled():return
  url,ok=QInputDialog.getMultiLineText(self,'Импорт фотографий','Ссылки на открытые публикации, по одной на строку:')
  if not ok or not url.strip():return
  urls=list(dict.fromkeys(x.strip() for x in url.splitlines() if x.strip()))
  if any(QUrl(x).scheme() not in ('http','https') for x in urls):QMessageBox.warning(self,'Импорт','Введите ссылку HTTP/HTTPS');return
  n,w,h=[s.value() for s in self.fields]
  self.last_queries=list(dict.fromkeys(getattr(self,'last_queries',[])+urls))
  e.stop.clear(); self.running=True; self.go.setEnabled(False); self.clear_button.setEnabled(False); self.import_button.setEnabled(False)
  self.progress.setRange(0,len(self.results)+n); self.progress.setValue(len(self.results))
  threading.Thread(target=e.import_pages,args=(urls,len(e.seen)+n,w,h),daemon=True).start()
 def research(self):
  queries=[x.strip() for x in self.query.toPlainText().splitlines() if x.strip()]
  if not queries:return
  dialog=QDialog(self); dialog.setWindowTitle('Поиск в открытых источниках'); dialog.resize(650,500)
  layout=QVBoxLayout(dialog); layout.addWidget(QLabel('Выберите запрос. Ссылки открываются в браузере; загрузка вручную.'))
  combo=QComboBox(); combo.addItems(queries); layout.addWidget(combo)
  for idx,(name,url) in enumerate(e.browser_links(queries[0])):
   btn=QPushButton(name); btn.clicked.connect(lambda checked=False,i=idx:QDesktopServices.openUrl(QUrl(e.browser_links(combo.currentText())[i][1]))); layout.addWidget(btn)
  dialog.exec()
 def clear_search(self):
  if self.running:return
  if not self.go.isEnabled() or not self.persist_chat():return
  self.chat_id=None; self.chat_name=None
  self.query.clear(); self.gallery.clear(); self.results.clear(); self.log.clear(); self.last_queries=[]; e.seen.clear(); self.progress.setValue(0); self.status.setText('Готов к поиску'); self.query.setFocus()
 def search(self):
  queries=[x.strip() for x in self.query.toPlainText().splitlines() if x.strip()]; sources=[f for f,c in self.sources if c.isChecked() or self.remote_job is not None]
  if not queries: QMessageBox.warning(self,'Поиск','Введите поисковый запрос.');return
  if not sources: QMessageBox.warning(self,'Поиск','Выберите хотя бы один источник в настройках.');return
  lo,hi=[x.value() for x in self.years]
  if lo>hi:QMessageBox.warning(self,'Поиск','Проверьте диапазон лет.');return
  if self.running or not self.go.isEnabled():return
  if self.results and not self.persist_chat():return
  self.last_queries=list(dict.fromkeys(getattr(self,'last_queries',[])+queries))
  try:
   import json
   history=Path.home()/'Library/Application Support/PhotoFinder Pro'; history.mkdir(parents=True,exist_ok=True)
   file=history/'history.json'; old=json.loads(file.read_text()) if file.exists() else []
   file.write_text(json.dumps([queries]+[x for x in old if x!=queries][:49],ensure_ascii=False),encoding='utf-8')
  except Exception as ex:self.log.appendPlainText(str(ex))
  self.refresh_history()
  n,w,h=[s.value() for s in self.fields]; self.log.clear(); e.stop.clear(); self.progress.setRange(0,len(self.results)+n); self.progress.setValue(len(self.results)); self.go.setEnabled(False); self.running=True; self.clear_button.setEnabled(False); self.import_button.setEnabled(False)
  threading.Thread(target=e.worker,args=(queries,len(e.seen)+n,w,h,sources,self.strict.isChecked(),lo,hi),daemon=True).start()
 def stop_search(self):
  e.stop.set(); self.stop_button.setEnabled(False); self.status.setText('Останавливаю поиск…')
 def poll(self):
  active=self.running or bool(self.results)
  self.transition_view(active)
  self.progress.setVisible(self.running); self.status.setVisible(active)
  for control in self.result_controls:control.setVisible(bool(self.results))
  self.go.setVisible(not self.running)
  self.stop_button.setVisible(self.running)
  self.remote_poll(); self.update_poll()
  while not e.Q.empty():
   kind,val=e.Q.get()
   if kind=='image':
    im=val[0].copy(); im.thumbnail((240,160)); buf=io.BytesIO(); im.save(buf,format='PNG'); pix=QPixmap(); pix.loadFromData(buf.getvalue()); item=QListWidgetItem(QIcon(pix),str(val[4])[:65]); item.setToolTip(str(val[4])+'\n'+str(val[3])+'\n'+str(val[2])+'\nСовпадение подписи: '+str(e.relevance(val[5],val[4]))+'%'); item.setData(Qt.ItemDataRole.UserRole,len(self.results)); self.results.append(val); self.gallery.addItem(item); self.progress.setValue(len(self.results)); self.status.setText(f'Найдено: {len(self.results)}' if not e.stop.is_set() else 'Останавливаю поиск…')
   elif kind=='done':
    items=[self.gallery.takeItem(0) for _ in range(self.gallery.count())]; items.sort(key=lambda i:e.rank_result(self.results[i.data(Qt.ItemDataRole.UserRole)]),reverse=True)
    for item in items:self.gallery.addItem(item)
    self.running=False; self.go.setEnabled(True); self.clear_button.setEnabled(True); self.import_button.setEnabled(True); self.stop_button.setEnabled(True); stopped=bool(val and val.get('stopped')); self.status.setText(('Поиск остановлен: ' if stopped else 'Поиск завершён: ')+str(len(self.results))); self.persist_chat(); self.remote_complete(stopped)
   else:self.log.appendPlainText(str(val))
 def preview(self,item):
  im,url,link,lic,title,query=self.results[item.data(Qt.ItemDataRole.UserRole)]
  dialog=QDialog(self); dialog.setWindowTitle('Просмотр фотографии'); dialog.resize(950,700)
  layout=QVBoxLayout(dialog); label=QLabel(str(title)); label.setWordWrap(True); layout.addWidget(label)
  area=QScrollArea(); area.setWidgetResizable(True); photo=QLabel(); photo.setAlignment(Qt.AlignmentFlag.AlignCenter)
  buf=io.BytesIO(); im.save(buf,format='PNG'); pix=QPixmap(); pix.loadFromData(buf.getvalue())
  photo.setPixmap(pix.scaled(900,540,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation)); area.setWidget(photo); layout.addWidget(area,1)
  info=QLabel('Запрос: '+str(query)+'\nЛицензия: '+str(lic)+' | '+str(im.width)+' × '+str(im.height)+'\nИсточник: '+str(link or url)); info.setWordWrap(True); layout.addWidget(info)
  button=QPushButton('Открыть источник'); address=str(link or url); button.setEnabled(QUrl(address).scheme() in ('http','https')); button.clicked.connect(lambda:QDesktopServices.openUrl(QUrl(address))); layout.addWidget(button)
  copy=QPushButton('Копировать ссылку на источник'); copy.clicked.connect(lambda:QApplication.clipboard().setText(address)); layout.addWidget(copy)
  dialog.exec()
 def save(self,all_items):
  rows=self.results if all_items else [self.results[i.data(Qt.ItemDataRole.UserRole)] for i in self.gallery.selectedItems()]
  if not rows:return
  folder=QFileDialog.getExistingDirectory(self,'Папка для фотографий')
  if not folder:return
  try:
   from datetime import datetime
   dest=Path(folder)/datetime.now().strftime('PhotoFinder_%Y%m%d_%H%M%S_%f'); dest.mkdir()
   with (dest/'sources.csv').open('w',encoding='utf-8-sig',newline='') as f:
    writer=csv.writer(f); writer.writerow(['File','Title','Query','Source','Image URL','License'])
    order={q:i for i,q in enumerate(getattr(self,'last_queries',[]))}
    rows=sorted(rows,key=lambda row:order.get(row[5],9999))
    for i,(im,url,link,lic,title,s) in enumerate(rows,1):
     name=f'{i:04d}.jpg'; im.save(dest/name,quality=94); writer.writerow([name,title,s,link,url,lic])
   QMessageBox.information(self,'Готово',f'Сохранено: {len(rows)}')
  except Exception as ex: QMessageBox.critical(self,'Ошибка',str(ex))
 def closeEvent(self,event):
  if self.running:
   QMessageBox.information(self,'PhotoFinder','Остановите поиск и дождитесь сохранения чата.'); event.ignore(); return
  if not self.persist_chat():event.ignore();return
  self.remote_shutdown.set(); e.stop.set()
  if self.awake_process is not None:self.awake_process.terminate()
  event.accept()

DARK_STYLE="QWidget {background:#212121;color:#ececec;font-size:14px;} QWidget#sidebar {background:#171717;} QWidget#sidebar QLabel,QWidget#sidebar QCheckBox {background:transparent;} QWidget#composer {background:#303030;border:1px solid #414141;border-radius:22px;} QWidget#composer QPlainTextEdit {background:#303030;border:0;} QPlainTextEdit,QSpinBox {background:#292929;border:1px solid #444;border-radius:9px;padding:8px;} QListWidget {background:#212121;border:0;} QPushButton {background:transparent;border:0;border-radius:10px;padding:10px;} QPushButton:hover,QPushButton:checked {background:#383838;} QWidget#sidebar QPushButton {text-align:left;} QPushButton#primary {background:#ededed;color:#171717;font-weight:700;border-radius:19px;font-size:19px;padding:0;} QPushButton:disabled {color:#777;} QListWidget::item:selected {background:#424242;border-radius:8px;} QListWidget#history {background:#171717;} QListWidget#history::item {padding:7px;border-radius:6px;} QListWidget#history::item:hover {background:#303030;} QProgressBar {border:0;background:#303030;border-radius:4px;text-align:center;max-height:12px;} QProgressBar::chunk {background:#8aa9ed;border-radius:4px;}"
LIGHT_STYLE="QWidget {background:#ffffff;color:#242424;font-size:14px;} QWidget#sidebar {background:#f4f4f4;} QWidget#sidebar QLabel,QWidget#sidebar QCheckBox {background:transparent;} QWidget#composer {background:#f1f1f1;border:1px solid #dedede;border-radius:22px;} QWidget#composer QPlainTextEdit {background:#f1f1f1;border:0;} QPlainTextEdit,QSpinBox {background:#f7f7f7;border:1px solid #cccccc;border-radius:9px;padding:8px;} QListWidget {background:#ffffff;border:0;} QPushButton {background:transparent;border:0;border-radius:10px;padding:10px;} QPushButton:hover,QPushButton:checked {background:#e7e7e7;} QWidget#sidebar QPushButton {text-align:left;} QPushButton#primary {background:#222222;color:#ffffff;font-weight:700;border-radius:19px;font-size:19px;padding:0;} QPushButton:disabled {color:#777;} QListWidget::item:selected {background:#dddddd;border-radius:8px;} QListWidget#history {background:#f4f4f4;} QListWidget#history::item {padding:7px;border-radius:6px;} QListWidget#history::item:hover {background:#f1f1f1;} QProgressBar {border:0;background:#f1f1f1;border-radius:4px;text-align:center;max-height:12px;} QProgressBar::chunk {background:#547dcc;border-radius:4px;}"
def main():
 app=QApplication(sys.argv); app.setApplicationName('PhotoFinder Pro'); app.setStyle('macintosh' if sys.platform=='darwin' else 'Fusion')
 app.setStyleSheet(DARK_STYLE)
 w=Window(); w.show(); sys.exit(app.exec())
if __name__=='__main__':main()
