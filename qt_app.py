import sys, threading, csv, io, zipfile, time, xml.etree.ElementTree as ET
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QSize, QUrl, QPropertyAnimation, QEasingCurve, QSettings
from PySide6.QtGui import QPixmap, QIcon, QKeySequence, QAction, QDesktopServices, QShortcut, QPalette
from PySide6.QtWidgets import (QApplication,QMainWindow,QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPlainTextEdit,QPushButton,QCheckBox,QSpinBox,QListWidget,QListWidgetItem,QFileDialog,QMessageBox,QProgressBar,QAbstractItemView,QDialog,QScrollArea,QComboBox,QInputDialog,QToolButton,QMenu,QSizePolicy,QGraphicsOpacityEffect,QLineEdit,QButtonGroup)
import engine as e
import qt_updater as updater
import queue, subprocess
import remote_agent as remote

class GalleryWidget(QListWidget):
 """Adapt grid columns to the usable width, after resizing settles."""
 def __init__(self):
  super().__init__()
  self.reflow_timer=QTimer(self); self.reflow_timer.setSingleShot(True); self.reflow_timer.timeout.connect(self.fit_grid)
 def resizeEvent(self,event):
  super().resizeEvent(event); self.reflow_timer.start(85)
 def fit_grid(self):
  if self.viewMode()!=QListWidget.ViewMode.IconMode:return
  width=max(220,self.viewport().width()-4)
  columns=max(1,width//245); cell=width//columns
  thumb=max(160,min(300,cell-28)); height=round(thumb*2/3)
  grid=QSize(cell,height+64); icon=QSize(thumb,height)
  if self.gridSize()!=grid:self.setGridSize(grid)
  if self.iconSize()!=icon:self.setIconSize(icon)

class FitPhoto(QLabel):
 """Fit the original image to the available preview area without changing the source."""
 def __init__(self):
  super().__init__()
  self.source=QPixmap(); self.setAlignment(Qt.AlignmentFlag.AlignCenter)
  self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Ignored)
  self.setMinimumSize(120,100); self.setObjectName('previewPhoto')
 def set_source(self,pix):
  self.source=pix; self.refit()
 def refit(self):
  if not self.source.isNull():
   self.setPixmap(self.source.scaled(self.contentsRect().size(),Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
 def resizeEvent(self,event):
  super().resizeEvent(event); self.refit()

class Window(QMainWindow):
 def __init__(self):
  super().__init__()
  self.setWindowTitle('PhotoFinder Pro '+updater.VERSION); self.resize(1280,850); self.setMinimumSize(900,600)
  self.results=[]; self.running=False; self.chat_id=None; self.chat_name=None
  self.preferences=QSettings('PhotoFinder','PhotoFinder Pro')
  self.animations=self.preferences.value('animations',True,type=bool)
  self._saved_chat_state=None; self._ui_state=None
  self.chat_dir=Path.home()/'Library/Application Support/PhotoFinder Pro/chats'; self.chat_dir.mkdir(parents=True,exist_ok=True)
  self.remote_shutdown=threading.Event(); self.remote_events=queue.Queue(); self.remote_job=None; self.remote_pending=False
  base=QWidget(); self.setCentralWidget(base); layout=QHBoxLayout(base); layout.setContentsMargins(0,0,0,0); layout.setSpacing(0)
  sidebar=QWidget(); sidebar.setObjectName('sidebar'); sidebar.setMinimumWidth(0); sidebar.setMaximumWidth(256); self.sidebar=sidebar; self.sidebar_animation=QPropertyAnimation(sidebar,b'maximumWidth',self); self.sidebar_animation.setDuration(220); self.sidebar_animation.setEasingCurve(QEasingCurve.Type.InOutCubic); layout.addWidget(sidebar); side=QVBoxLayout(sidebar); side.setContentsMargins(14,18,14,18); side.setSpacing(7)
  brand=QLabel('PhotoFinder Pro'); brand.setObjectName('brand'); side.addWidget(brand)
  subtitle=QLabel('Фотоархив'); subtitle.setObjectName('muted'); side.addWidget(subtitle)
  side.addSpacing(12)
  self.sources=[]
  for fn,name in [(e.russian_photo,'История России в фотографиях'),(e.pastvu,'PastVu'),(e.news,'СМИ'),(e.historical_press,'Региональные СМИ'),(e.vk,'VK (открытый поиск)'),(e.telegram,'Telegram'),(e.social_archives,'OK / Дзен'),(e.commons,'Wikimedia'),(e.openverse,'Openverse'),(e.loc,'Library of Congress'),(e.archive,'Internet Archive (тест)')]:
   c=QCheckBox(name); c.setChecked(True); c.hide(); self.sources.append((fn,c))
  settings=QWidget(); settings_layout=QVBoxLayout(settings); settings_layout.setContentsMargins(0,0,0,0); settings_layout.setSpacing(7)
  self.settings_dialog=QDialog(self); self.settings_dialog.setWindowTitle('Настройки PhotoFinder'); self.settings_dialog.resize(450,620); settings_root=QVBoxLayout(self.settings_dialog)
  settings_scroll=QScrollArea(); settings_scroll.setWidgetResizable(True); settings_root.addWidget(settings_scroll)
  settings_content=QWidget(); settings_scroll.setWidget(settings_content); settings_box=QVBoxLayout(settings_content); settings_box.setContentsMargins(8,8,8,8); settings_box.setSpacing(9); settings_box.addWidget(settings)
  source_dialog=QDialog(self); source_dialog.setWindowTitle('Источники поиска'); source_layout=QVBoxLayout(source_dialog)
  for fn,box in self.sources:source_layout.addWidget(box); box.show()
  source_button=QPushButton('Источники поиска…'); source_button.clicked.connect(source_dialog.exec); settings_box.addWidget(source_button)
  settings_toggle=QPushButton('⚙  Настройки'); settings_toggle.clicked.connect(self.settings_dialog.show); 
  self.fields=[]
  for name,value,maximum in [('Количество',50,500),('Мин. ширина',600,1920),('Мин. высота',400,1920)]:
   settings_layout.addWidget(QLabel(name)); s=QSpinBox(); s.setRange(1,maximum); s.setValue(value); settings_layout.addWidget(s); self.fields.append(s)
  self.strict=QCheckBox('Строгий поиск по подписи'); settings_layout.addWidget(self.strict)
  self.years=[]
  for label,value in [('Год от',1970),('Год до',2009)]:
   settings_layout.addWidget(QLabel(label)); spin=QSpinBox(); spin.setRange(1900,2026); spin.setValue(value); settings_layout.addWidget(spin); self.years.append(spin)
  self.remote_status=QLabel('● Удалённый доступ выключен'); self.remote_status.setWordWrap(True); 
  self.remote_btn=QPushButton('Включить удалённый доступ'); self.remote_btn.clicked.connect(self.toggle_remote); settings_box.addWidget(self.remote_btn)
  self.update_events=queue.Queue(); self.update_button=QPushButton('Обновить'); self.update_button.clicked.connect(self.check_update); settings_box.addWidget(self.update_button)
  for label,fn in [('Открыть проект',self.open_project),('Удалённые фотографии',self.open_remote_folder)]:
   btn=QPushButton(label); btn.clicked.connect(fn); side.addWidget(btn)
  new_search=QPushButton('＋  Новый чат'); new_search.setObjectName('newChat'); new_search.clicked.connect(self.clear_search); side.insertWidget(3,new_search); self.new_chat_button=new_search
  side.addSpacing(13); chats_label=QLabel('Чаты'); chats_label.setObjectName('sectionLabel'); side.addWidget(chats_label)
  self.chat_filter=QLineEdit(); self.chat_filter.setPlaceholderText('Найти чат…'); self.chat_filter.setClearButtonEnabled(True); side.addWidget(self.chat_filter)
  self.history_list=QListWidget(); self.history_list.setObjectName('history'); side.addWidget(self.history_list,1)
  self.history_list.itemClicked.connect(self.open_chat); self.history_list.itemActivated.connect(self.open_chat)
  self.chat_filter.textChanged.connect(self.filter_history)
  self.history_list.setTextElideMode(Qt.TextElideMode.ElideRight)
  self.history_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu); self.history_list.customContextMenuRequested.connect(self.chat_menu)
  footer=QHBoxLayout(); side.addLayout(footer); settings_toggle.setText('⚙'); settings_toggle.setToolTip('Настройки и обновления'); settings_toggle.setFixedSize(38,34); footer.addWidget(settings_toggle); self.remote_status.setText('● Локально'); self.remote_status.setObjectName('muted'); footer.addWidget(self.remote_status,1)
  workspace=QWidget(); layout.addWidget(workspace,1); main=QVBoxLayout(workspace); main.setContentsMargins(26,18,26,18); main.setSpacing(10)
  header=QHBoxLayout(); main.addLayout(header)
  toggle=QPushButton('☰'); toggle.setToolTip('Показать или скрыть боковую панель'); toggle.clicked.connect(self.toggle_sidebar); toggle.setObjectName('quiet'); toggle.setFixedSize(38,34); header.addWidget(toggle)
  self.header_title=QLabel('Новый поиск'); self.header_title.setObjectName('headerTitle'); self.header_title.setTextFormat(Qt.TextFormat.PlainText); self.header_title.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Preferred); header.addWidget(self.header_title,1)
  self.header_context=QLabel(''); self.header_context.setObjectName('muted'); header.addWidget(self.header_context)
  self.query=QPlainTextEdit(); self.query.setPlaceholderText('Что ищем? Один запрос на строку'); self.query.setFixedHeight(76)
  tools_panel=QWidget(); tools_panel.setObjectName('toolPanel'); tools_layout=QVBoxLayout(tools_panel); tools_layout.setContentsMargins(0,8,0,2); tools_layout.setSpacing(4)
  self.tools_panel=tools_panel; self.tools_animation=QPropertyAnimation(tools_panel,b'maximumHeight',self); self.tools_animation.setDuration(190); self.tools_animation.setEasingCurve(QEasingCurve.Type.InOutCubic); self.tools_animation.finished.connect(self.finish_tools)
  tools_toggle=QPushButton('＋  Инструменты'); tools_toggle.setObjectName('quiet'); tools_toggle.setCheckable(True); tools_toggle.toggled.connect(self.toggle_tools); self.tools_toggle=tools_toggle; tools_panel.setMaximumHeight(0); tools_panel.hide()
  scriptbar=QHBoxLayout(); tools_layout.addLayout(scriptbar)
  for label,fn in [('Загрузить сценарий',self.load_script),('Извлечь запросы',self.extract_script),('Отчёт по пробелам',self.gaps)]:
   btn=QPushButton(label); btn.setObjectName('toolButton'); btn.clicked.connect(fn); scriptbar.addWidget(btn)
  browser_button=QPushButton('Поиск в Яндексе и других источниках'); browser_button.setObjectName('toolButton'); browser_button.clicked.connect(self.research); tools_layout.addWidget(browser_button)
  self.import_button=QPushButton('Импорт фото по ссылке'); self.import_button.setObjectName('toolButton'); self.import_button.clicked.connect(self.import_link); tools_layout.addWidget(self.import_button)
  bar=QHBoxLayout()
  self.go=QPushButton('Найти  ↑'); self.go.setObjectName('primary'); self.go.setToolTip('Начать поиск (⌘ + Enter)'); self.go.setMinimumHeight(38); self.go.clicked.connect(self.search)
  self.stop_button=QPushButton('■  Остановить'); self.stop_button.setObjectName('stopButton'); self.stop_button.clicked.connect(self.stop_search); self.stop_button.hide()
  self.clear_button=QPushButton('Новый поиск'); self.clear_button.clicked.connect(self.clear_search); self.clear_button.hide()
  self.progress=QProgressBar(); self.progress.setTextVisible(False); main.addWidget(self.progress); self.progress.hide()
  status_row=QHBoxLayout(); main.addLayout(status_row)
  self.status=QLabel('Готов к поиску'); self.status.setObjectName('sectionLabel'); status_row.addWidget(self.status); status_row.addStretch()
  gallery_bar=QHBoxLayout(); gallery_bar.setSpacing(6); main.addLayout(gallery_bar)
  self.selection_label=QLabel(''); self.selection_label.setObjectName('muted'); self.selection_label.setMinimumWidth(95); gallery_bar.addWidget(self.selection_label)
  gallery_bar.addStretch()
  self.save_selected=QPushButton('↓ Выбранные'); self.save_selected.clicked.connect(lambda:self.save(False)); gallery_bar.addWidget(self.save_selected)
  allsave=QPushButton('↓ Все'); allsave.setToolTip('Экспортировать все фотографии чата, независимо от фильтра'); allsave.clicked.connect(lambda:self.save(True)); gallery_bar.addWidget(allsave)
  self.result_controls=[self.selection_label,self.save_selected,allsave]
  filter_row=QHBoxLayout(); filter_row.setSpacing(8); main.addLayout(filter_row)
  self.topic_filter=QComboBox(); self.topic_filter.addItem('Все темы',None); self.topic_filter.setMinimumContentsLength(12); self.topic_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon); self.topic_filter.setMaximumWidth(360); filter_row.addWidget(self.topic_filter)
  self.caption_filter=QCheckBox('Только с подписью'); self.caption_filter.setToolTip('Наличие подписи источника не подтверждает личность, дату или права.'); filter_row.addWidget(self.caption_filter)
  self.visible_count=QLabel(''); self.visible_count.setObjectName('muted'); filter_row.addWidget(self.visible_count); filter_row.addStretch()
  self.result_controls.extend([self.topic_filter,self.caption_filter,self.visible_count])
  self.gallery_buttons=QButtonGroup(self); self.gallery_buttons.setExclusive(True); self.mode_buttons={}
  for label,mode in [('Сетка',QListWidget.ViewMode.IconMode),('Список',QListWidget.ViewMode.ListMode)]:
   btn=QPushButton(label); btn.setObjectName('segment'); btn.setCheckable(True); self.gallery_buttons.addButton(btn); self.mode_buttons[mode]=btn; btn.clicked.connect(lambda checked=False,m=mode:self.gallery_mode(m)); gallery_bar.addWidget(btn); self.result_controls.append(btn)
  self.gallery=GalleryWidget(); self.gallery.setObjectName('gallery'); self.gallery.setResizeMode(QListWidget.ResizeMode.Adjust); self.gallery.setMovement(QListWidget.Movement.Static); self.gallery.setLayoutMode(QListWidget.LayoutMode.Batched); self.gallery.setBatchSize(48)
  self.gallery.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection); self.gallery.setWordWrap(True); self.gallery.setMouseTracking(True); self.gallery.setTextElideMode(Qt.TextElideMode.ElideRight)
  main.addWidget(self.gallery,1); self.gallery.itemDoubleClicked.connect(self.preview); self.gallery.itemSelectionChanged.connect(self.update_selection)
  self.topic_filter.currentIndexChanged.connect(self.filter_gallery); self.caption_filter.toggled.connect(self.filter_gallery)
  self.gallery_mode(QListWidget.ViewMode.ListMode if self.preferences.value('gallery_mode','grid')=='list' else QListWidget.ViewMode.IconMode)
  self.preview_shortcut=QShortcut(QKeySequence(Qt.Key.Key_Space),self.gallery); self.preview_shortcut.setContext(Qt.ShortcutContext.WidgetShortcut); self.preview_shortcut.activated.connect(lambda:self.preview(self.gallery.currentItem()))
  self.welcome=QWidget(); welcome_layout=QVBoxLayout(self.welcome); welcome_layout.setAlignment(Qt.AlignmentFlag.AlignCenter); welcome_layout.setSpacing(12)
  mark=QLabel('▧'); mark.setObjectName('welcomeMark'); mark.setAlignment(Qt.AlignmentFlag.AlignCenter); welcome_layout.addWidget(mark,0,Qt.AlignmentFlag.AlignHCenter)
  welcome_title=QLabel('Найди кадры для своей истории'); self.welcome_title=welcome_title; welcome_title.setObjectName('welcomeTitle'); welcome_title.setAlignment(Qt.AlignmentFlag.AlignCenter); welcome_title.setWordWrap(True); welcome_layout.addWidget(welcome_title)
  welcome_hint=QLabel('Укажи людей, место или событие — по одному запросу на строку.'); self.welcome_hint=welcome_hint; welcome_hint.setObjectName('muted'); welcome_hint.setWordWrap(True); welcome_hint.setAlignment(Qt.AlignmentFlag.AlignCenter); welcome_layout.addWidget(welcome_hint)
  main.insertWidget(main.indexOf(self.gallery),self.welcome,1)
  self.gallery.hide(); self.gallery.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel); self.history_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel); self._active_view=None
  composer=QWidget(); composer.setObjectName('composer'); compose=QVBoxLayout(composer); compose.setContentsMargins(13,10,13,10); compose.setSpacing(6); compose.addWidget(self.query); compose.addWidget(tools_panel)
  bar.addWidget(tools_toggle); bar.addStretch(); bar.addWidget(self.stop_button); bar.addWidget(self.go); compose.addLayout(bar)
  composer.setMaximumWidth(900); composer.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Preferred); composer_row=QHBoxLayout(); composer_row.addStretch(1); composer_row.addWidget(composer,12); composer_row.addStretch(1); main.addLayout(composer_row)
  self.search_shortcut=QShortcut(QKeySequence('Ctrl+Return'),self.query); self.search_shortcut.activated.connect(self.search)
  self.log=QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumHeight(95); main.addWidget(self.log); self.log.hide()
  view=self.menuBar().addMenu('Вид'); logs=QAction('Журнал поиска',self); logs.setCheckable(True); logs.toggled.connect(self.log.setVisible); view.addAction(logs)
  menu=self.menuBar().addMenu('Правка')
  for name,method,key in [('Копировать','copy',QKeySequence.StandardKey.Copy),('Вставить','paste',QKeySequence.StandardKey.Paste),('Вырезать','cut',QKeySequence.StandardKey.Cut),('Выделить всё','selectAll',QKeySequence.StandardKey.SelectAll),('Отменить','undo',QKeySequence.StandardKey.Undo)]:
   act=QAction(name,self); act.setShortcut(QKeySequence(key)); act.triggered.connect(lambda checked=False,m=method:self.edit(m)); menu.addAction(act)
  history_action=QAction('История запросов',self); history_action.triggered.connect(self.history); view.addAction(history_action)
  projects=self.menuBar().addMenu('Проект')
  for label,fn in [('Сохранить проект',self.save_project),('Открыть проект',self.open_project),('Экспорт для VideoAssembler',lambda:self.save(True)),('Отчёт по темам',self.coverage_report),('Диагностика поиска',self.search_diagnostics)]:
   act=QAction(label,self); act.triggered.connect(fn); projects.addAction(act)
  remote_menu=self.menuBar().addMenu('Удалённое управление')
  remote_action=QAction('Подключить GitHub Remote',self); remote_action.triggered.connect(self.enable_remote); remote_menu.addAction(remote_action)
  off=QAction('Выключить удалённый доступ',self); off.triggered.connect(self.disable_remote); remote_menu.addAction(off)
  self.awake_process=None
  self.awake_toggle=QCheckBox('Не усыплять Mac'); settings_box.addWidget(self.awake_toggle)
  self.awake_toggle.toggled.connect(self.sync_awake)
  self.remote_auto=QCheckBox('Подключаться при запуске'); settings_box.addWidget(self.remote_auto)
  for fn,checkbox in self.sources:
   key='source/'+fn.__name__; checkbox.setChecked(self.preferences.value(key,True,type=bool)); checkbox.toggled.connect(lambda checked,k=key:self.preferences.setValue(k,checked))
  self.remote_auto.setChecked(self.preferences.value('remote_auto',False,type=bool)); self.remote_auto.toggled.connect(lambda checked:self.preferences.setValue('remote_auto',checked))
  self.awake_toggle.setChecked(self.preferences.value('remote_awake',False,type=bool)); self.awake_toggle.toggled.connect(lambda checked:self.preferences.setValue('remote_awake',checked))
  theme=QComboBox(); theme.addItems(['Тёмная','Светлая','Системная']); theme.setCurrentIndex(self.preferences.value('theme',0,type=int)); settings_box.addWidget(QLabel('Оформление')); settings_box.addWidget(theme)
  motion=QCheckBox('Плавные анимации'); motion.setChecked(self.animations); motion.toggled.connect(self.set_animations); settings_box.addWidget(motion)
  settings_box.addStretch()
  theme.currentIndexChanged.connect(self.apply_theme); self.apply_theme(theme.currentIndex())
  if self.remote_auto.isChecked(): QTimer.singleShot(500,self.enable_remote)
  self.timer=QTimer(self); self.timer.timeout.connect(self.poll); self.timer.start(50); self.query.setFocus(); self.refresh_history(); self.refresh_ui()
 def set_animations(self,enabled):
  self.animations=enabled; self.preferences.setValue('animations',enabled)
  if not enabled:
   self.sidebar_animation.stop(); self.sidebar.setMaximumWidth(256 if getattr(self,'sidebar_open',True) else 0)
   self.tools_animation.stop(); self.finish_tools()
   if getattr(self,'view_animation',None):self.view_animation.stop()
   for widget in (self.gallery,self.welcome):widget.setGraphicsEffect(None)
 def toggle_sidebar(self):
  a=self.sidebar_animation; a.stop(); width=self.sidebar.maximumWidth(); target=0 if getattr(self,'sidebar_open',True) else 256; self.sidebar_open=bool(target)
  if not self.animations:self.sidebar.setMaximumWidth(target);return
  a.setStartValue(width); a.setEndValue(target); a.start()
 def toggle_tools(self,opened):
  a=self.tools_animation; a.stop(); panel=self.tools_panel
  if opened:panel.show()
  start=panel.height() if panel.isVisible() else 0
  target=panel.sizeHint().height() if opened else 0
  if not self.animations:self.finish_tools(); return
  panel.setMaximumHeight(start); a.setStartValue(start); a.setEndValue(target); a.start()
 def finish_tools(self):
  opened=self.tools_toggle.isChecked()
  self.tools_panel.setMaximumHeight(16777215 if opened else 0); self.tools_panel.setVisible(opened)
 def transition_view(self,active):
  if self._active_view==active:return
  self._active_view=active
  if getattr(self,'view_animation',None):
   self.view_animation.stop(); self.view_animation.deleteLater(); self.view_animation=None
  for old in (self.gallery,self.welcome):old.setGraphicsEffect(None)
  self.welcome.setVisible(not active); self.gallery.setVisible(active)
  if not self.animations:return
  widget=self.gallery if active else self.welcome
  effect=QGraphicsOpacityEffect(widget); widget.setGraphicsEffect(effect); effect.setOpacity(0.55)
  a=QPropertyAnimation(effect,b'opacity',self); a.setDuration(170); a.setStartValue(0.55); a.setEndValue(1.0); a.setEasingCurve(QEasingCurve.Type.OutCubic); self.view_animation=a
  a.finished.connect(lambda:widget.setGraphicsEffect(None)); a.start()
 def apply_theme(self,index):
  self.preferences.setValue('theme',index)
  app=QApplication.instance()
  if index==2:
   app.setStyleSheet(''); index=0 if app.palette().color(QPalette.ColorRole.Window).lightness()<128 else 1
  app.setStyleSheet(DARK_STYLE if index==0 else LIGHT_STYLE)
 def filter_history(self,text=None):
  needle=self.chat_filter.text().strip().casefold()
  for i in range(self.history_list.count()):
   item=self.history_list.item(i); item.setHidden(needle not in item.text().casefold())
 def reset_gallery_filters(self):
  self.topic_filter.blockSignals(True); self.topic_filter.clear(); self.topic_filter.addItem('Все темы',None); self.topic_filter.blockSignals(False)
  self.caption_filter.setChecked(False); self.visible_count.clear()
 def filter_item(self,item):
  row=self.results[item.data(Qt.ItemDataRole.UserRole)]; selected_topic=self.topic_filter.currentData()
  visible=(selected_topic is None or row[5]==selected_topic) and (not self.caption_filter.isChecked() or e.has_caption(row[4]))
  if not visible:item.setSelected(False)
  item.setHidden(not visible)
 def filter_gallery(self,*args):
  for i in range(self.gallery.count()):self.filter_item(self.gallery.item(i))
  self.update_visible_count(); self.update_selection()
 def update_visible_count(self):
  if self.topic_filter.currentIndex()==0 and not self.caption_filter.isChecked():self.visible_count.clear();return
  visible=sum(not self.gallery.item(i).isHidden() for i in range(self.gallery.count()))
  self.visible_count.setText(f'{visible} из {len(self.results)}')
 def update_selection(self):
  count=len(self.gallery.selectedItems()); self.selection_label.setText('Выбрано: '+str(count) if count else '')
  self.save_selected.setEnabled(bool(count) and not self.running)
 def refresh_history(self):
  import json
  self.history_list.clear()
  for path in sorted(self.chat_dir.glob('*.pfp'),key=lambda p:p.stat().st_mtime,reverse=True):
   try:
    with zipfile.ZipFile(path) as z:data=json.loads(z.read('project.json'))
    item=QListWidgetItem(data.get('name','Чат')+' · '+str(len(data['rows']))+' фото')
    item.setToolTip(data.get('name','Чат')+' • '+str(len(data['rows']))+' фото'); item.setData(Qt.ItemDataRole.UserRole,path.stem); self.history_list.addItem(item)
    if path.stem==self.chat_id:self.history_list.setCurrentItem(item)
   except Exception as ex:self.log.appendPlainText(str(ex))
  self.filter_history()
 def persist_chat(self):
  import json,os,tempfile,uuid
  query=self.query.toPlainText()
  if not self.chat_id and not (query.strip() or self.results):return True
  if not self.chat_id:self.chat_id=uuid.uuid4().hex; self.chat_name=(query.strip().splitlines() or ['Новый чат'])[0][:80]
  state=(self.chat_id,self.chat_name,query,tuple(getattr(self,'last_queries',[])),tuple(id(row) for row in self.results))
  if self._saved_chat_state==state and (self.chat_dir/(self.chat_id+'.pfp')).exists():return True
  tmp=None
  try:
   fd,tmp=tempfile.mkstemp(dir=self.chat_dir); os.close(fd)
   with zipfile.ZipFile(tmp,'w',compression=zipfile.ZIP_STORED) as z:
    rows=[]
    for i,(im,url,link,lic,title,q) in enumerate(self.results):
     buf=io.BytesIO(); im.save(buf,format='PNG'); z.writestr(f'images/{i}.png',buf.getvalue()); rows.append([url,link,lic,title,q])
    z.writestr('project.json',json.dumps({'version':1,'name':self.chat_name,'query':query,'queries':getattr(self,'last_queries',[]),'rows':rows},ensure_ascii=False))
   os.replace(tmp,self.chat_dir/(self.chat_id+'.pfp')); tmp=None
   self._saved_chat_state=state; self.refresh_history(); return True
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
   self.chat_id=ident; self.chat_name=data['name']; self.results.clear(); self.gallery.clear(); self.reset_gallery_filters(); e.seen.clear()
   self.query.setPlainText(data['query']); self.last_queries=data['queries']
   for row in rows:
    px=list(row[0].resize((9,8)).convert('L').getdata()); e.seen.add(sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8)))
    e.Q.put(('image',row))
   self.running=True; self.go.setEnabled(False); self.progress.setRange(0,max(1,len(rows))); self.progress.setValue(0); e.Q.put(('done',None))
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
     self.chat_id=None; self.chat_name=None; self.results.clear(); self.gallery.clear(); self.reset_gallery_filters(); self.query.clear(); self.last_queries=[]; e.seen.clear()
    self.refresh_history()
   except OSError as ex:QMessageBox.warning(self,'Чат',str(ex))
 def gallery_mode(self,mode):
  grid=mode==QListWidget.ViewMode.IconMode
  self.gallery.setViewMode(mode); self.gallery.setFlow(QListWidget.Flow.LeftToRight if grid else QListWidget.Flow.TopToBottom); self.gallery.setWrapping(grid)
  self.gallery.setGridSize(QSize(260,218) if grid else QSize()); self.gallery.setIconSize(QSize(228,152) if grid else QSize(112,76)); self.gallery.setUniformItemSizes(True); self.gallery.setSpacing(5)
  self.gallery.setResizeMode(QListWidget.ResizeMode.Adjust); self.gallery.setMovement(QListWidget.Movement.Static)
  if grid:self.gallery.reflow_timer.start(85)
  self.mode_buttons[mode].setChecked(True)
  self.preferences.setValue('gallery_mode','grid' if grid else 'list')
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
   self.chat_id=None; self.chat_name=None; self.results.clear(); self.gallery.clear(); self.reset_gallery_filters(); e.seen.clear(); self.query.setPlainText(data['query']); self.last_queries=data['queries']
   for row in rows:
    px=list(row[0].resize((9,8)).convert('L').getdata()); e.seen.add(sum((px[y*9+x]>px[y*9+x+1])<<(y*8+x) for y in range(8) for x in range(8)))
    e.Q.put(('image',row))
   self.running=True; self.go.setEnabled(False); self.progress.setRange(0,max(1,len(rows))); self.progress.setValue(0); e.Q.put(('done',None))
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
  self.remote_status.setText('● Локально'); self.remote_status.setStyleSheet(''); self.remote_btn.setText('Включить удалённый доступ')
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
  self.remote_btn.setText('Выключить удалённый доступ'); self.remote_status.setText('● Онлайн'); self.remote_status.setStyleSheet('color:#55c99a')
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
    self.chat_id=None; self.chat_name=None; self.results.clear(); self.gallery.clear(); self.reset_gallery_filters(); self.last_queries=[]; e.seen.clear()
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
  self._progress_limit=len(self.results)+n; self.progress.setRange(0,0)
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
  self.query.clear(); self.gallery.clear(); self.reset_gallery_filters(); self.results.clear(); self.log.clear(); self.last_queries=[]; e.seen.clear(); self.progress.setRange(0,1); self.progress.setValue(0); self.status.setText('Готов к поиску'); self.query.setFocus()
 def search(self):
  if self.running or not self.go.isEnabled():return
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
  n,w,h=[s.value() for s in self.fields]; self.log.clear(); e.stop.clear(); self._progress_limit=len(self.results)+n; self.progress.setRange(0,0); self.go.setEnabled(False); self.running=True; self.clear_button.setEnabled(False); self.import_button.setEnabled(False)
  threading.Thread(target=e.worker,args=(queries,len(e.seen)+n,w,h,sources,self.strict.isChecked(),lo,hi),daemon=True).start()
 def stop_search(self):
  e.stop.set(); self.stop_button.setEnabled(False); self.status.setText('Останавливаю поиск…')
 def refresh_ui(self):
  active=self.running or bool(self.results); self.transition_view(active)
  empty_result=not active and bool(self.chat_id) and bool(getattr(self,'last_queries',[]))
  state=(self.running,bool(self.results),self.go.isEnabled(),empty_result)
  if state!=self._ui_state:
   self._ui_state=state
   self.progress.setVisible(self.running); self.status.setVisible(active or empty_result)
   self.welcome_title.setText('Фотографии не найдены' if empty_result else 'Найди кадры для своей истории')
   self.welcome_hint.setText('Попробуй изменить запрос или расширить источники и диапазон лет.' if empty_result else 'Укажи людей, место или событие — по одному запросу на строку.')
   for control in self.result_controls:control.setVisible(bool(self.results))
   self.go.setVisible(not self.running); self.stop_button.setVisible(self.running)
   self.new_chat_button.setEnabled(not self.running and self.go.isEnabled()); self.history_list.setEnabled(not self.running and self.go.isEnabled())
   self.update_selection()
  title=(self.chat_name or (self.query.toPlainText().strip().splitlines() or ['Новый поиск'])[0][:80]) if active or empty_result else 'Новый поиск'
  if self.header_title.text()!=title:self.header_title.setText(title); self.header_title.setToolTip(title)
  context='Поиск…' if self.running else ''
  if self.header_context.text()!=context:self.header_context.setText(context)
 def poll(self):
  self.remote_poll(); self.update_poll()
  # Bound work per tick so an incoming batch cannot freeze scrolling/transitions.
  deadline=time.monotonic()+0.016; processed=0
  while processed<32 and time.monotonic()<deadline:
   try:kind,val=e.Q.get_nowait()
   except queue.Empty:break
   processed+=1
   if kind=='image':
    im=val[0].copy(); im.thumbnail((300,200)); buf=io.BytesIO(); im.convert('RGB').save(buf,format='JPEG',quality=88)
    pix=QPixmap(); pix.loadFromData(buf.getvalue())
    title=str(val[4] or '').strip() or 'Без подписи'; short=title[:65]+('…' if len(title)>65 else '')
    item=QListWidgetItem(QIcon(pix),short+'\n'+str(val[0].width)+' × '+str(val[0].height))
    item.setToolTip(title+'\n'+str(val[3])+'\n'+str(val[2])+'\nСовпадение подписи: '+str(e.relevance(val[5],val[4]))+'%')
    item.setData(Qt.ItemDataRole.UserRole,len(self.results)); self.results.append(val); self.gallery.addItem(item)
    if self.topic_filter.findData(val[5])<0:self.topic_filter.addItem(str(val[5])[:80],val[5])
    self.filter_item(item); self.update_visible_count()
    if self.progress.maximum()==0:self.progress.setRange(0,max(1,self._progress_limit))
    self.progress.setValue(len(self.results))
    self.status.setText(f'Найдено: {len(self.results)}' if not e.stop.is_set() else 'Останавливаю поиск…')
   elif kind=='done':
    self.gallery.setUpdatesEnabled(False)
    try:
     selected={item.data(Qt.ItemDataRole.UserRole) for item in self.gallery.selectedItems()}
     items=[self.gallery.takeItem(0) for _ in range(self.gallery.count())]; items.sort(key=lambda i:e.rank_result(self.results[i.data(Qt.ItemDataRole.UserRole)]),reverse=True)
     for item in items:
      self.gallery.addItem(item); item.setSelected(item.data(Qt.ItemDataRole.UserRole) in selected)
    finally:self.gallery.setUpdatesEnabled(True)
    self.filter_gallery()
    self.running=False; self.go.setEnabled(True); self.clear_button.setEnabled(True); self.import_button.setEnabled(True); self.stop_button.setEnabled(True); stopped=bool(val and val.get('stopped')); self.status.setText(('Поиск остановлен: ' if stopped else 'Поиск завершён: ')+str(len(self.results))); self.persist_chat(); self.remote_complete(stopped)
   else:self.log.appendPlainText(str(val))
  self.refresh_ui()
 def preview(self,item):
  if item is None or item.isHidden():return
  # Snapshot the current order so an incoming search batch cannot change navigation.
  ids=[self.gallery.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.gallery.count()) if not self.gallery.item(i).isHidden()]
  if not ids:return
  index=ids.index(item.data(Qt.ItemDataRole.UserRole))
  rows=[self.results[i] for i in ids]
  dialog=QDialog(self); dialog.setWindowTitle('Просмотр фотографии'); dialog.resize(980,720); dialog.setMinimumSize(520,400)
  layout=QVBoxLayout(dialog); layout.setContentsMargins(18,16,18,16); layout.setSpacing(10)
  toolbar=QHBoxLayout(); layout.addLayout(toolbar)
  prev=QPushButton('‹'); prev.setObjectName('quiet'); prev.setToolTip('Предыдущая фотография'); prev.setFixedSize(36,34); toolbar.addWidget(prev)
  next_button=QPushButton('›'); next_button.setObjectName('quiet'); next_button.setToolTip('Следующая фотография'); next_button.setFixedSize(36,34); toolbar.addWidget(next_button)
  counter=QLabel(); counter.setObjectName('muted'); toolbar.addWidget(counter); toolbar.addStretch()
  close=QPushButton('Закрыть'); close.clicked.connect(dialog.accept); toolbar.addWidget(close)
  photo=FitPhoto(); layout.addWidget(photo,1)
  label=QLabel(); label.setObjectName('headerTitle'); label.setWordWrap(True); label.setTextFormat(Qt.TextFormat.PlainText); label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); layout.addWidget(label)
  info=QLabel(); info.setWordWrap(True); info.setTextFormat(Qt.TextFormat.PlainText); info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); info.setObjectName('muted'); layout.addWidget(info)
  actions=QHBoxLayout(); layout.addLayout(actions)
  source=QPushButton('Открыть источник ↗'); source.setObjectName('accentButton'); actions.addWidget(source)
  copy=QPushButton('Копировать ссылку'); actions.addWidget(copy); actions.addStretch()
  address=''
  def show_photo(delta=0):
   nonlocal index,address
   index=max(0,min(len(rows)-1,index+delta))
   im,url,link,lic,title,query=rows[index]; address=str(link or url)
   image=im.copy(); image.thumbnail((2200,1600)); buf=io.BytesIO(); image.save(buf,format='PNG'); pix=QPixmap(); pix.loadFromData(buf.getvalue()); photo.set_source(pix)
   label.setText(str(title or '').strip() or 'Без подписи'); info.setText(f'{im.width} × {im.height}  ·  Лицензия: {lic}\nЗапрос: {query}\nИсточник: {address[:200]}'+('…' if len(address)>200 else ''))
   info.setToolTip(address); counter.setText(f'{index+1} / {len(rows)}')
   prev.setEnabled(index>0); next_button.setEnabled(index<len(rows)-1); source.setEnabled(QUrl(address).scheme() in ('http','https')); copy.setEnabled(bool(address)); copy.setText('Копировать ссылку')
  def copy_link():
   QApplication.clipboard().setText(address); copy.setText('Скопировано')
  prev.clicked.connect(lambda:show_photo(-1)); next_button.clicked.connect(lambda:show_photo(1))
  source.clicked.connect(lambda:QDesktopServices.openUrl(QUrl(address))); copy.clicked.connect(copy_link)
  for key,delta in [(Qt.Key.Key_Left,-1),(Qt.Key.Key_Right,1)]:
   shortcut=QShortcut(QKeySequence(key),dialog); shortcut.activated.connect(lambda d=delta:show_photo(d))
  show_photo(); dialog.exec()
 def search_diagnostics(self):
  import re
  raw=self.log.toPlainText()
  lines=['Диагностика последнего поиска','']
  for pattern,label in [(r'HTTP Error 403|Forbidden','Отказ в доступе (403)'),(r'429|Too Many Requests','Ограничение частоты запросов'),(r'captcha|проверка в браузере|требуется проверка','Проверка браузера'),(r'timed out|timeout|тайм-аут','Тайм-аут сети'),(r'getaddrinfo|Resolving|Name or service not known','Ошибка DNS')]:
   count=len(re.findall(pattern,raw,re.I))
   if count:lines.append(f'{label}: {count} совпадений в журнале')
  lines.extend(['','VPN может влиять на доступность сайтов; журнал сам по себе не доказывает причину.','','Полный журнал:',raw or 'Поиск ещё не запускался.'])
  dialog=QDialog(self);dialog.setWindowTitle('Диагностика поиска');dialog.resize(780,540)
  layout=QVBoxLayout(dialog);report=QPlainTextEdit();report.setReadOnly(True);report.setPlainText('\n'.join(lines));layout.addWidget(report)
  copy=QPushButton('Копировать диагностику');copy.clicked.connect(lambda:QApplication.clipboard().setText(report.toPlainText()));layout.addWidget(copy)
  dialog.exec()
 def coverage_text(self,rows):
  queries=list(dict.fromkeys(getattr(self,'last_queries',[])+[r[5] for r in rows]))
  lines=['PhotoFinder Pro — отчёт по темам','Подпись источника не гарантирует достоверность или право использования.','']
  for q in queries:
   matches=[r for r in rows if r[5]==q]
   captioned=sum(e.has_caption(r[4]) for r in matches)
   lines.append(f'{q}: {len(matches)} фото, с подписью {captioned}, без подписи {len(matches)-captioned}')
   if not matches:lines.append('  Нужен ручной архивный поиск или историческая реконструкция YouGen.')
  return '\n'.join(lines)+'\n'
 def coverage_report(self):
  dialog=QDialog(self);dialog.setWindowTitle('Отчёт по темам');dialog.resize(680,460)
  layout=QVBoxLayout(dialog); report=QPlainTextEdit();report.setReadOnly(True);report.setPlainText(self.coverage_text(self.results));layout.addWidget(report)
  copy=QPushButton('Копировать отчёт');copy.clicked.connect(lambda:QApplication.clipboard().setText(report.toPlainText()));layout.addWidget(copy)
  dialog.exec()
 def save(self,all_items):
  if self.running:return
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
   (dest/'coverage.txt').write_text(self.coverage_text(rows),encoding='utf-8')
   QMessageBox.information(self,'Готово',f'Сохранено: {len(rows)}\n{dest}')
  except Exception as ex: QMessageBox.critical(self,'Ошибка',str(ex))
 def closeEvent(self,event):
  if self.running:
   QMessageBox.information(self,'PhotoFinder','Остановите поиск и дождитесь сохранения чата.'); event.ignore(); return
  if not self.persist_chat():event.ignore();return
  self.remote_shutdown.set(); e.stop.set()
  if self.awake_process is not None:self.awake_process.terminate()
  event.accept()

def make_style(dark):
 colors=dict(bg='#1c2028',side='#161a22',surface='#252c37',hover='#303b4c',text='#e7edf5',muted='#a3afbf',line='#3b4658',accent='#86b4ff',ink='#13223a',selected='#354b6c',card='#252c37',canvas='#12161d') if dark else dict(bg='#f8f9fc',side='#edf0f5',surface='#ffffff',hover='#e6edf9',text='#202a3a',muted='#647287',line='#d6dfea',accent='#235fbd',ink='#ffffff',selected='#d6e5fc',card='#ffffff',canvas='#e8edf5')
 css="""
 QWidget { background:$bg; color:$text; font-size:14px; }
 QDialog { background:$bg; }
 QWidget#sidebar { background:$side; border-right:1px solid $line; }
 QWidget#sidebar QLabel, QWidget#sidebar QCheckBox { background:transparent; }
 QLabel#brand { font-size:21px; font-weight:700; }
 QLabel#muted { color:$muted; font-size:12px; }
 QLabel#sectionLabel { font-size:13px; font-weight:600; }
 QLabel#headerTitle { font-size:17px; font-weight:600; }
 QLabel#welcomeTitle { font-size:25px; font-weight:600; }
 QLabel#welcomeMark { background:$surface; color:$accent; font-size:34px; border:1px solid $line; border-radius:17px; padding:8px 18px; }
 QWidget#composer { background:$surface; border:1px solid $line; border-radius:18px; }
 QWidget#composer QPlainTextEdit, QWidget#toolPanel { background:$surface; border:0; }
 QPlainTextEdit, QLineEdit, QSpinBox { background:$surface; border:1px solid $line; border-radius:8px; padding:7px; selection-background-color:$selected; }
 QLineEdit:focus, QSpinBox:focus { border-color:$accent; }
 QListWidget { background:$bg; border:0; outline:0; }
 QListWidget#history { background:$side; }
 QListWidget#history::item { padding:9px 7px; border-radius:8px; margin:1px 0; }
 QListWidget#gallery::item { background:$card; border:1px solid $line; border-radius:11px; padding:7px; }
 QListWidget#gallery::item:hover, QListWidget#history::item:hover { background:$hover; }
 QListWidget#gallery::item:selected, QListWidget#history::item:selected { background:$selected; border:1px solid $accent; color:$text; }
 QPushButton { background:transparent; border:1px solid transparent; border-radius:8px; padding:7px 10px; }
 QPushButton:hover { background:$hover; }
 QPushButton:pressed, QPushButton:checked { background:$selected; }
 QPushButton:focus { border-color:$accent; }
 QWidget#sidebar QPushButton { text-align:left; }
 QPushButton#newChat { background:$surface; border-color:$line; font-weight:600; }
 QPushButton#newChat:hover { background:$hover; border-color:$accent; }
 QPushButton#primary, QPushButton#accentButton { background:$accent; color:$ink; font-weight:600; padding:8px 15px; }
 QPushButton#primary:hover, QPushButton#accentButton:hover { border:1px solid $text; }
 QPushButton#quiet, QPushButton#toolButton, QPushButton#segment { color:$muted; }
 QPushButton#segment:checked { color:$text; border-color:$line; background:$selected; }
 QPushButton#stopButton { border-color:$line; }
 QPushButton:disabled { color:$muted; background:transparent; }
 QProgressBar { border:0; background:$surface; border-radius:3px; max-height:5px; }
 QProgressBar::chunk { background:$accent; border-radius:3px; }
 QScrollArea { border:0; }
 QScrollBar:vertical { width:9px; background:transparent; margin:2px; }
 QScrollBar::handle:vertical { background:$line; border-radius:3px; min-height:24px; }
 QScrollBar::handle:vertical:hover { background:$muted; }
 QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
 QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }
 QScrollBar:horizontal { height:9px; background:transparent; margin:2px; }
 QScrollBar::handle:horizontal { background:$line; border-radius:3px; min-width:24px; }
 QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width:0; }
 QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background:transparent; }
 QLabel#previewPhoto { background:$canvas; border-radius:10px; }
 """
 for key,value in colors.items():css=css.replace('$'+key,value)
 return css
DARK_STYLE=make_style(True)
LIGHT_STYLE=make_style(False)
def main():
 app=QApplication(sys.argv); app.setApplicationName('PhotoFinder Pro'); app.setStyle('macintosh' if sys.platform=='darwin' else 'Fusion')
 app.setStyleSheet(DARK_STYLE)
 w=Window(); w.show(); sys.exit(app.exec())
if __name__=='__main__':main()
