"""Nexora desktop workspace with integrated tools."""
import os, sys, time, threading, queue, webbrowser, subprocess, traceback, uuid, faulthandler, tkinter as tk
import app_install
import app_update
from tkinter import filedialog, messagebox
from pathlib import Path
from PIL import Image, ImageDraw
from calculator_page import CalculatorPage
from clearable_input import ClearableEntry, ClearableTextbox
from engine import data_dir, human, eta, load_state, save_state
from hexflow import HexPage
from nexora_version import VERSION
from tasks import new_task, parse_links
from runtime import LogService, Runtime, tail, redact
from updater import check_release, needs_update, RELEASES
from pzbflow import ArchivePage

if __name__=="__main__" and len(sys.argv)>2 and sys.argv[1]=="--self-test":
    from selftest import run
    sys.exit(run(sys.argv[2]))

if __name__=="__main__" and len(sys.argv)>2 and sys.argv[1]=="--update-self-test":
    import json
    notes=[];result={}
    try:
        result.update(ok=True,**check_release(notes.append))
    except Exception as e:result.update(ok=False,error=str(e))
    result["diagnostics"]=notes
    Path(sys.argv[2]).write_text(json.dumps(result,ensure_ascii=True,indent=2),encoding="utf-8")
    sys.exit(0 if result["ok"] else 1)

import customtkinter as ctk
ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")
BG=("#F5F5F7","#1B1B1F"); SIDE=("#ECECF0","#222226"); CARD=("#FFFFFF","#29292D")
TEXT=("#1D1D1F","#F5F5F7"); MUTED=("#73737A","#A1A1AA"); BORDER=("#E3E3E8","#39393E")
BLUE=("#007AFF","#0A84FF"); BLUEH=("#0068D9","#0877E6"); SOFT=("#E9F2FF","#243C5A")
GREEN=("#20844B","#5DCE87"); ORANGE=("#B56A10","#FBBF62")
FONT="Helvetica Neue" if sys.platform=="darwin" else "Segoe UI"
TASK_FILTERS={"all":"全部任务","running":"下载中","paused":"已暂停","complete":"已完成","error":"需要处理"}
def font(size=13,weight="normal"): return ctk.CTkFont(family=FONT,size=size,weight=weight)
def label(parent,text="",size=13,color=TEXT,weight="normal",**kw):
    return ctk.CTkLabel(parent,text=text,font=font(size,weight),text_color=color,**kw)
def btn(parent,text,command,primary=False,**kw):
    return ctk.CTkButton(parent,text=text,command=command,height=34,corner_radius=9,font=font(13,"bold"),
        fg_color=BLUE if primary else ("#F0F0F3","#39393E"),hover_color=BLUEH if primary else ("#E1E1E7","#48484E"),
        text_color="#FFFFFF" if primary else TEXT,**kw)
def state_text(t):
    st=t["status"]
    if st=="active" and not t.get("speed") and time.monotonic()-t.get("stalled_at",time.monotonic())>12: return "等待连接 · 自动重试"
    return {"starting":"正在准备","waiting":"排队中","active":"下载中","paused":"已暂停","retrying":"连接中断 · 正在重试","complete":"已完成","error":"需要处理","stopped":"等待恢复"}.get(st,st)
class AutoHidingTaskList(ctk.CTkFrame):
    """Explicit canvas geometry and conditional scrollbar, independent of CTkScrollableFrame."""
    def __init__(self,parent,**kwargs):
        super().__init__(parent,fg_color="transparent",corner_radius=0)
        self.scrollbar_visible=False;self._visibility_job=None
        self.grid_rowconfigure(0,weight=1);self.grid_columnconfigure(0,weight=1)
        self._parent_canvas=tk.Canvas(self,highlightthickness=0,bd=0,bg=self._apply_appearance_mode(BG))
        self._parent_canvas.grid(row=0,column=0,sticky="nsew")
        self._scrollbar=ctk.CTkScrollbar(self,orientation="vertical",command=self._parent_canvas.yview,
            fg_color=BG,button_color=BORDER,button_hover_color=("#C4C4CB","#55555D"),width=12)
        self._scrollbar.grid(row=0,column=1,sticky="ns",padx=(8,0));self._scrollbar.grid_remove()
        self._parent_canvas.configure(yscrollcommand=self._scrollbar.set)
        self.content=ctk.CTkFrame(self._parent_canvas,fg_color=BG,corner_radius=0)
        self.content.grid_columnconfigure(0,weight=1)
        self._window=self._parent_canvas.create_window(0,0,window=self.content,anchor="nw")
        self._parent_canvas.bind("<Configure>",self._queue_visibility,add="+")
        self.content.bind("<Configure>",self._queue_visibility,add="+")
        self._parent_canvas.bind_all("<MouseWheel>",self._wheel,add="+")
        self._parent_canvas.bind_all("<Button-4>",self._wheel,add="+")
        self._parent_canvas.bind_all("<Button-5>",self._wheel,add="+")
        self._queue_visibility()
    def _set_appearance_mode(self,mode_string):
        super()._set_appearance_mode(mode_string)
        if hasattr(self,"_parent_canvas"):
            try:self._parent_canvas.configure(bg=self._apply_appearance_mode(BG))
            except tk.TclError:pass
    def _wheel(self,event):
        if not self.scrollbar_visible or not self.winfo_ismapped():return
        try:
            w=self.winfo_containing(event.x_root,event.y_root)
            while w is not None and w is not self:w=getattr(w,"master",None)
            if w is not self:return
            n=getattr(event,"num",0)
            delta=-1 if n==4 else 1 if n==5 else -int(event.delta/120) if abs(event.delta)>=120 else (-1 if event.delta>0 else 1 if event.delta<0 else 0)
            if delta:self._parent_canvas.yview_scroll(delta,"units");return "break"
        except tk.TclError:pass
    def _queue_visibility(self,event=None):
        if self._visibility_job is not None:
            try:self._parent_canvas.after_cancel(self._visibility_job)
            except tk.TclError:pass
        # Root-owned timer survives child card destruction; recompute after geometry settles.
        self._visibility_job=self._parent_canvas.after(30,self._sync_visibility)
    def _sync_visibility(self):
        self._visibility_job=None
        try:
            canvas=self._parent_canvas
            viewport=canvas.winfo_height();width=canvas.winfo_width()
            content=max(1,self.content.winfo_reqheight())
            overflow=bool(self.winfo_ismapped()) and viewport>1 and content>viewport+1
            if overflow!=self.scrollbar_visible:
                if overflow:self._scrollbar.grid()
                else:self._scrollbar.grid_remove()
                self.scrollbar_visible=overflow
            if viewport>1 and width>1:
                target_width=max(1,width);target_height=max(1,content)
                if int(float(canvas.itemcget(self._window,"width") or "0"))!=target_width or int(float(canvas.itemcget(self._window,"height") or "0"))!=target_height:
                    canvas.itemconfigure(self._window,width=target_width,height=target_height)
                region=(0,0,target_width,target_height)
                current=tuple(int(float(x)) for x in canvas.tk.splitlist(canvas.cget("scrollregion")))
                if current!=region:canvas.configure(scrollregion=region)
                if not overflow:canvas.yview_moveto(0)
        except (tk.TclError,ValueError):pass
    def destroy(self):
        if self._visibility_job is not None:
            try:self._parent_canvas.after_cancel(self._visibility_job)
            except tk.TclError:pass
        super().destroy()

class TaskCard(ctk.CTkFrame):
    def __init__(self,parent,app,task):
        super().__init__(parent,fg_color=CARD,border_width=1,border_color=BORDER,corner_radius=15)
        self.app=app; self.t=task; self.grid_columnconfigure(0,weight=1)
        top=ctk.CTkFrame(self,fg_color="transparent"); top.grid(row=0,column=0,columnspan=2,sticky="ew",padx=18,pady=(12,4)); top.grid_columnconfigure(1,weight=1)
        icon=ctk.CTkFrame(top,width=40,height=44,fg_color=SOFT,corner_radius=11); icon.grid(row=0,column=0,rowspan=2,padx=(0,12),sticky="ns"); icon.grid_propagate(False)
        label(icon,"↓",22,BLUE,"bold").place(relx=.5,rely=.5,anchor="center")
        self.title=label(top,"",15,TEXT,"bold",anchor="w");self.title.grid(row=0,column=1,sticky="ew")
        self.meta=label(top,"",12,MUTED,anchor="w"); self.meta.grid(row=1,column=1,sticky="ew")
        self.status=label(top,"",12,BLUE,"bold",anchor="e");self.status.grid(row=0,column=2,sticky="e",padx=(8,0))
        self.percent=label(top,"",13,TEXT,"bold",anchor="e");self.percent.grid(row=1,column=2,sticky="e")
        self.progress=ctk.CTkProgressBar(self,height=7,corner_radius=4,fg_color=BORDER,progress_color=BLUE);self.progress.grid(row=1,column=0,columnspan=2,sticky="ew",padx=18,pady=(7,7))
        bottom=ctk.CTkFrame(self,fg_color="transparent");bottom.grid(row=2,column=0,columnspan=2,sticky="ew",padx=18,pady=(0,12));bottom.grid_columnconfigure(0,weight=1)
        self.detail=label(bottom,"",12,MUTED,anchor="w");self.detail.grid(row=0,column=0,sticky="w")
        self.action=btn(bottom,"暂停",lambda:app.toggle(self.t),width=80);self.action.grid(row=0,column=1,padx=(8,6))
        self.folder=btn(bottom,"目录",lambda:app.open_folder(self.t),width=60);self.folder.grid(row=0,column=2)
        self.remove=btn(bottom,"移除",lambda:app.remove(self.t),width=60);self.remove.grid(row=0,column=3,padx=(6,0))
        self.error=label(self,"",11,ORANGE,anchor="w",justify="left",wraplength=530)
        self.signature=None;self.update_card()
    def update_card(self):
        t=self.t; st=t["status"]; done=t.get("done",0); total=t.get("total",0); speed=t.get("speed",0)
        signature=(st,done,total,speed,t.get("conn"),t.get("intent"),t.get("error"),state_text(t),t["id"] in self.app.pending,self.app.closing,int(max(0,t.get("retry_at",0)-time.monotonic())) if st=="retrying" else 0)
        if signature==self.signature:return
        self.signature=signature
        percent=100 if st=="complete" else min(100,done*100/total) if total else 0
        n=t["name"]; self.title.configure(text=n if len(n)<=68 else n[:39]+"…"+n[-23:])
        self.meta.configure(text=f"{human(done)} / {human(total) if total else '未知大小'}")
        self.status.configure(text=state_text(t),text_color=GREEN if st=="complete" else ORANGE if st in ("error","retrying","paused") else BLUE)
        self.percent.configure(text=f"{percent:.1f}%")
        self.progress.set(percent/100); self.progress.configure(progress_color=GREEN if st=="complete" else ("#9C9CA4","#666670") if st=="paused" else BLUE)
        if st=="active":
            detail=f"{human(speed,True)}  ·  剩余 {eta((total-done)/speed if total and speed else None)}  ·  {t.get('conn',0)} 个连接"
        elif st=="retrying": detail=f"自动重试 · {max(0,int(t.get('retry_at',0)-time.monotonic()))} 秒后"
        elif st=="paused": detail="已保留下载进度"
        elif st=="complete": detail="下载完成"
        elif st=="error": detail="点击继续重试"
        else: detail="等待内核或下载连接"
        self.detail.configure(text=detail)
        self.action.configure(text="继续" if t.get("intent")!="run" or st=="paused" else "暂停",state="disabled" if st=="complete" or t["id"] in self.app.pending or self.app.closing else "normal",
                              fg_color=BLUE if st in ("paused","error") else ("#F0F0F3","#39393E"),text_color="#FFFFFF" if st in ("paused","error") else TEXT)
        self.remove.configure(state="disabled" if t["id"] in self.app.pending or self.app.closing else "normal")
        err=t.get("error","")
        if err and st in ("error","retrying"):
            self.error.configure(text=err[:240]);self.error.grid(row=3,column=0,columnspan=2,sticky="ew",padx=18,pady=(0,10))
        else:self.error.grid_remove()

class LogPage(ctk.CTkFrame):
    """Persistent in-window log view. No refresh work while hidden."""
    CHOICES={"应用日志":"app.log","更新安装":"update-install.log","Aria2 内核":"aria2.log","上次内核日志":"aria2.previous.log","内核启动输出":"aria2-console.log","卡顿诊断":"hang.log"}
    def __init__(self,parent,app):
        super().__init__(parent,fg_color=BG,corner_radius=0)
        self.app=app;self.directory=app.store/"logs";self.active=False;self._job=None
        self._reading=False;self._out=queue.Queue();self._last_request=0;self.current="";self.displayed_source=None
        self.grid_columnconfigure(0,weight=1);self.grid_rowconfigure(2,weight=1)
        top=ctk.CTkFrame(self,fg_color="transparent");top.grid(row=0,column=0,sticky="ew",padx=26,pady=(25,12))
        label(top,"运行日志",26,TEXT,"bold",anchor="w").pack(side="left")
        bar=ctk.CTkFrame(self,fg_color="transparent");bar.grid(row=1,column=0,sticky="ew",padx=28,pady=(0,12))
        self.selected=tk.StringVar(value="应用日志");self.auto=tk.BooleanVar(value=True)
        self.menu=ctk.CTkOptionMenu(bar,values=list(self.CHOICES),variable=self.selected,width=145,command=self.select_source)
        self.menu.pack(side="left")
        ctk.CTkSwitch(bar,text="自动刷新",variable=self.auto,font=font(12),command=self.auto_changed).pack(side="left",padx=12)
        self.box=ctk.CTkTextbox(self,corner_radius=12,border_width=1,border_color=BORDER,fg_color=CARD,wrap="none",font=ctk.CTkFont(family="Menlo" if sys.platform=="darwin" else "Consolas",size=11))
        self.box.grid(row=2,column=0,sticky="nsew",padx=26,pady=(0,10));self.box.configure(state="disabled")
        footer=ctk.CTkFrame(self,fg_color="transparent");footer.grid(row=3,column=0,sticky="ew",padx=26,pady=(0,16))
        self.note=label(footer,"最近日志 · 敏感链接参数已隐藏",11,MUTED);self.note.pack(side="left")
        btn(footer,"打开目录",lambda:app.open_folder({"directory":str(self.directory)}),width=76).pack(side="right")
        self.export_button=btn(footer,"导出",self.export,width=65);self.export_button.pack(side="right",padx=6)
        self.copy_button=btn(footer,"复制",self.copy,width=65);self.copy_button.pack(side="right")
        btn(footer,"刷新",self.request,width=65).pack(side="right",padx=6)
        self._set_ready(False)
    def _set_ready(self,ready):
        state="normal" if ready else "disabled"
        self.copy_button.configure(state=state);self.export_button.configure(state=state)
    def activate(self):
        if self.active:return
        self.active=True;self.request();self._schedule(100)
    def deactivate(self):
        self.active=False
        if self._job is not None:
            try:self.after_cancel(self._job)
            except tk.TclError:pass
            self._job=None
    def _schedule(self,delay=250):
        if self.active and self._job is None:self._job=self.after(delay,self._update)
    def select_source(self,name):
        self.selected.set(name);self.displayed_source=None;self.current="";self._set_ready(False)
        self._render("正在读取…",True);self.request()
    def auto_changed(self):
        if self.auto.get():self.request()
    def request(self):
        if not self.active or self._reading:return
        self._reading=True;self._last_request=time.monotonic();name=self.selected.get()
        def read():
            try:
                p=self.directory/self.CHOICES[name]
                if name=="Aria2 内核" and not p.exists():p=self.app.store/"aria2.log"
                value=redact(tail(p))
            except Exception as e:value=f"读取日志失败：{e}"
            self._out.put((name,value))
        threading.Thread(target=read,daemon=True,name="LogReader").start()
    def _render(self,value,reset=False):
        # Follow the tail only if already at the bottom (or choosing a new source).
        try:
            x=self.box._textbox.xview()[0];y,last=self.box._textbox.yview()
        except (tk.TclError,IndexError):x=0;y=0;last=1
        self.box.configure(state="normal");self.box.delete("1.0","end");self.box.insert("end",value)
        if reset or last>.995:self.box.see("end")
        else:self.box._textbox.yview_moveto(y)
        self.box._textbox.xview_moveto(0 if reset else x);self.box.configure(state="disabled")
    def _update(self):
        self._job=None
        if not self.active:return
        try:
            name,value=self._out.get_nowait();self._reading=False
            if name==self.selected.get():
                changed=self.displayed_source!=name
                if changed or value!=self.current:self._render(value,changed)
                self.current=value;self.displayed_source=name;self._set_ready(True)
            else:self.request()
        except queue.Empty:pass
        except Exception as e:
            self.app.log.error("日志页面刷新失败：%s",e)
        finally:
            if self.auto.get() and not self._reading and time.monotonic()-self._last_request>=1.5:self.request()
            self._schedule()
    def copy(self):
        if self.displayed_source!=self.selected.get():return
        self.clipboard_clear();self.clipboard_append(self.current);self.note.configure(text="日志已复制")
    def export(self):
        if self.displayed_source!=self.selected.get():return
        p=self.app.native_dialog(filedialog.asksaveasfilename,parent=self.app.root,defaultextension=".log",initialfile="Nexora-"+self.CHOICES[self.selected.get()],filetypes=[("日志文本",("*.txt","*.log"))])
        if p:
            content=self.current
            def write():
                try:Path(p).write_text(content,encoding="utf-8")
                except Exception as e:
                    self.app.log.error("导出日志失败: %s",e)
            threading.Thread(target=write,daemon=True).start()
    def destroy(self):
        self.deactivate();super().destroy()

class AppUpdatePanel(ctk.CTkFrame):
    CHECK_LABEL = f"检查更新 · v{VERSION}"

    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.startup_id = self.poll_id = None
        self.busy = False
        self.downloaded = None
        self.release = None
        self.grid_columnconfigure(0, weight=1)
        self.button = btn(self, self.CHECK_LABEL, self.activate, width=160)
        self.button.grid(row=0, column=0, sticky="ew")

    def schedule_startup(self):
        self.startup_id = self.after(650, self.check_at_startup)

    def check_at_startup(self):
        self.startup_id = None
        self.start(automatic=True)

    def activate(self):
        if self.downloaded is not None and self.downloaded.is_file():
            self.install()
        else:
            self.downloaded = None
            self.start()

    def install(self):
        if self.busy or self.cancel.is_set():
            return
        self.busy = True
        self.button.configure(text="正在准备安装…", state="disabled")
        download, release = self.downloaded, self.release
        directory = self.app.store / "updates"
        self.app.log.info("应用更新：准备安装 v%s", release.version)

        def work():
            try:
                plan = app_install.prepare_install(release, download, directory, self.cancel)
                app_install.start_installer(plan, self.cancel)
                self.app.log.info("应用更新：v%s 安装助手已启动，正在退出应用", release.version)
                self.events.put(("restart", None))
            except Exception as exc:
                if not self.cancel.is_set():
                    self.app.log.error("应用更新：准备安装 v%s 失败（%s）：%s", release.version, type(exc).__name__, exc)
                self.events.put(("install_error", str(exc)))

        threading.Thread(target=work, name="NexoraPrepareInstall", daemon=True).start()
        self.poll_id = self.after(100, self.poll)

    def start(self, automatic=False):
        if self.busy or self.downloaded is not None or self.cancel.is_set():
            return
        if self.startup_id is not None:
            self.after_cancel(self.startup_id)
            self.startup_id = None
        self.busy = True
        self.button.configure(text="正在检查更新…", state="disabled")
        directory = self.app.store / "updates"
        self.app.log.info("应用更新：%s检查，当前 v%s", "自动" if automatic else "手动", VERSION)

        def work():
            release = None
            try:
                release = app_update.check_for_update(cancel=self.cancel)
                if release is None:
                    self.app.log.info("应用更新：当前已是最新稳定版")
                    self.events.put(("current", automatic))
                    return
                self.app.log.info("应用更新：发现 v%s，开始下载 %s（%s）", release.version, release.filename, human(release.size))
                self.events.put(("progress", (release.version, 0)))
                last_percent = 0

                def progress(done, total):
                    nonlocal last_percent
                    percent = done * 100 // total
                    if percent != last_percent:
                        self.events.put(("progress", (release.version, percent)))
                        last_percent = percent

                path = app_update.download_update(release, directory, progress, self.cancel)
                self.app.log.info("应用更新：v%s 下载完成，安装包校验通过", release.version)
                self.events.put(("ready", (release, path)))
            except Exception as exc:
                if not self.cancel.is_set():
                    stage = f"下载 v{release.version}" if release else "检查版本"
                    self.app.log.warning("应用更新：%s失败（%s）：%s", stage, type(exc).__name__, exc)
                self.events.put(("error", not automatic or release is not None))

        threading.Thread(target=work, name="NexoraAppUpdate", daemon=True).start()
        self.poll_id = self.after(100, self.poll)

    def poll(self):
        self.poll_id = None
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                if self.busy:
                    self.poll_id = self.after(100, self.poll)
                return
            if kind == "progress":
                version, percent = value
                self.button.configure(text=f"下载 v{version} · {percent}%")
                continue
            self.busy = False
            if kind == "restart":
                self.app.close()
                return
            button_text = self.CHECK_LABEL
            if kind == "ready":
                self.release, self.downloaded = value
                button_text = "安装并重启"
            elif kind == "install_error":
                self.downloaded = None
                self.release = None
                self.app.native_dialog(messagebox.showerror,"安装更新失败",value,parent=self.app.root)
            elif kind == "current" and not value:
                button_text = f"已是最新 · v{VERSION}"
            elif kind == "error" and value:
                button_text = "更新失败 · 重试"
            self.button.configure(text=button_text, state="normal")

    def shutdown(self):
        self.cancel.set()
        for callback_id in (self.startup_id, self.poll_id):
            if callback_id is not None:
                self.after_cancel(callback_id)
        self.startup_id = self.poll_id = None


class App:
    def __init__(self,root,start_worker=True,store=None):
        self.root=root;root.title("Nexora");root.geometry("1120x720");root.minsize(880,640);root.configure(fg_color=BG)
        self.store=Path(store) if store is not None else data_dir()
        self.log=LogService(self.store)
        self.log.info("Nexora v%s 启动（%s）", VERSION, sys.platform)
        self.tasks=[];self.worker=None;self.ready=False;self.version="";self.closing=False
        self.filter="all";self.page="home";self.cards={};self.pending=set();self.update_queue=queue.Queue();self.checking=False;self.dialog=None
        self.task_page=None;self.aria2_status="准备就绪"
        self.directory=str(Path.home()/"Downloads");self.threads=16;self.log_page=None;self.archive_page=None;self.hex_page=None;self.calculator_page=None
        self.add_request=None;self.add_button=None;self.nav_signature=None;self.engine_signature=None;self.heartbeat=time.monotonic();self.watch_stop=threading.Event();self.modal_depth=0;self.update_dialog=None
        try:self.build()
        except Exception:
            self.log.error("初始化界面失败：%s",traceback.format_exc())
            self.log.close()
            raise
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.report_callback_exception=self.callback_error
        if self.log.startup_error:
            self.set_main_status("无法写入应用日志："+str(self.log.startup_error))
        if start_worker:
            self.app_updates.schedule_startup()
            root.after(2500, lambda: threading.Thread(target=app_install.cleanup_installers,
                                                       args=(self.store/"updates",),daemon=True).start())
            try:
                self.worker=Runtime(self.store,log=self.log);self.worker.start()
                root.after(100,self.poll);root.after(250,self.heartbeat_tick)
                threading.Thread(target=self.watchdog,name="UIWatchdog",daemon=True).start()
            except Exception as e:
                self.log.error("Aria2 后台启动失败：%s",e)
                self.set_aria2_status("后台启动失败："+str(e))
    def callback_error(self,exc,value,tb):
        self.log.error("界面回调异常：%s","".join(traceback.format_exception(exc,value,tb)))
        self.set_main_status("界面操作异常，请查看运行日志")
    def heartbeat_tick(self):
        self.heartbeat=time.monotonic()
        if not self.closing:self.root.after(500,self.heartbeat_tick)
    def native_dialog(self,fn,*args,**kwargs):
        # macOS modal dialogs may suspend the Tk event loop until acknowledged.
        self.modal_depth+=1;started=time.monotonic();self.heartbeat=started
        try:return fn(*args,**kwargs)
        finally:
            elapsed=time.monotonic()-started;self.modal_depth=max(0,self.modal_depth-1);self.heartbeat=time.monotonic()
            if elapsed>8:self.log.info("原生对话框等待用户 %.1f 秒，已返回",elapsed)
    def watchdog(self):
        last=0
        while not self.watch_stop.wait(2):
            if self.modal_depth or self.closing:continue
            delay=time.monotonic()-self.heartbeat
            if delay>8 and time.monotonic()-last>30:
                last=time.monotonic()
                if not self.closing:
                    self.log.warning("界面心跳延迟 %.1f 秒，记录线程调用栈",delay)
                    try:
                        p=self.log.directory/"hang.log"
                        if p.exists() and p.stat().st_size>1024*1024:p.unlink()
                        with p.open("a",encoding="utf-8") as f:
                            f.write("\n"+time.strftime("%Y-%m-%d %H:%M:%S")+" UI latency "+str(round(delay,1))+"s\n");f.flush();faulthandler.dump_traceback(file=f,all_threads=True)
                    except Exception:pass
    def build(self):
        r=self.root;r.grid_columnconfigure(1,weight=1);r.grid_rowconfigure(0,weight=1)
        side=ctk.CTkFrame(r,fg_color=SIDE,corner_radius=0,width=204);side.grid(row=0,column=0,sticky="ns");side.grid_propagate(False)
        side.grid_columnconfigure(0,weight=1);side.grid_rowconfigure(3,weight=1)
        brand=ctk.CTkFrame(side,fg_color="transparent");brand.grid(row=0,column=0,sticky="ew",padx=18,pady=(22,14))
        with Image.open(Path(__file__).resolve().parent/"assets"/"icon.png") as icon:
            logo=ctk.CTkImage(light_image=icon.copy(),size=(44,44))
        ctk.CTkLabel(brand,text="",image=logo,width=44,height=44).pack()
        label(brand,"Many tools. One workspace.",11,MUTED).pack()
        self.home_nav=btn(side,"工具首页",self.show_home,width=160);self.home_nav.grid(row=1,column=0,padx=14,pady=3,sticky="ew")
        self.tools={
            "tasks": ("Aria2","下载工具",self.show_aria2),
            "archive": ("Pzb","文件工具",self.show_archive),
            "hex": ("Hex","文件工具",self.show_hex),
            "calculator": ("程序员计算器","开发工具",self.show_calculator),
        }
        self.favorites_file=self.store/"favorites.json"
        saved_favorites=load_state(self.favorites_file)
        self.favorites={key for key in self.tools if isinstance(saved_favorites,list) and key in saved_favorites}
        favorite_group=ctk.CTkFrame(side,fg_color="transparent")
        favorite_group.grid(row=2,column=0,sticky="ew")
        label(favorite_group,"收藏夹",11,MUTED,"bold").pack(anchor="w",padx=20,pady=(10,5))
        self.favorite_menu=tk.Menu(r,tearoff=False)
        self.favorite_buttons={}
        for key,(name,_,action) in self.tools.items():
            button=btn(favorite_group,name,action,width=160)
            self.bind_tool_menu(button,key)
            self.favorite_buttons[key]=button
        self.refresh_favorites()
        self.log_nav=btn(side,"日志",self.show_logs,width=160);self.log_nav.grid(row=4,column=0,padx=14,pady=(0,5),sticky="ew")
        self.app_updates=AppUpdatePanel(side,self);self.app_updates.grid(row=5,column=0,sticky="ew",padx=14,pady=(0,10))
        self.workspace=ctk.CTkFrame(r,fg_color=BG,corner_radius=0);self.workspace.grid(row=0,column=1,sticky="nsew");self.workspace.grid_columnconfigure(0,weight=1);self.workspace.grid_rowconfigure(0,weight=1)
        self.main_status=label(r,"",12,MUTED,anchor="w")
        r.bind("<Command-n>" if sys.platform=="darwin" else "<Control-n>",lambda _:self.new_download())
        r.bind("<KeyPress>",self.handle_tool_key)
        self.show_home()
    def set_main_status(self,text):
        self.main_status.configure(text=text)
        self.main_status.grid(row=1,column=1,sticky="ew",padx=26,pady=(0,10))
    def set_aria2_status(self,text):
        self.aria2_status=text
        if self.task_page is not None:self.footer.configure(text=text)
    def build_aria2(self):
        main=ctk.CTkFrame(self.workspace,fg_color=BG,corner_radius=0)
        main.grid_columnconfigure(0,weight=1);main.grid_rowconfigure(3,weight=1)
        head=ctk.CTkFrame(main,fg_color="transparent");head.grid(row=0,column=0,sticky="ew",padx=26,pady=(25,12));head.grid_columnconfigure(0,weight=1)
        label(head,"Aria2",26,TEXT,"bold").grid(row=0,column=0,sticky="w")
        btn(head,"＋ 新建下载",self.new_download,True,width=130).grid(row=0,column=1,sticky="e")
        filters=ctk.CTkFrame(main,fg_color=SIDE,corner_radius=9)
        filters.grid(row=1,column=0,sticky="ew",padx=26,pady=(0,12))
        self.nav={}
        for i,(key,name) in enumerate(TASK_FILTERS.items()):
            filters.grid_columnconfigure(i,weight=1,uniform="task_filters")
            button=ctk.CTkButton(filters,text=name,command=lambda k=key:self.select_task_filter(k),width=0,height=32,corner_radius=7,font=font(13,"bold"),fg_color="transparent",hover_color=("#DDDEE4","#34343A"),text_color=TEXT)
            button.grid(row=0,column=i,sticky="ew",padx=3,pady=3);self.nav[key]=button
        self.summary=label(main,"",13,MUTED,anchor="w");self.summary.grid(row=2,column=0,sticky="ew",padx=28,pady=(0,12))
        self.list=AutoHidingTaskList(main,fg_color="transparent",corner_radius=0,scrollbar_button_color=BORDER);self.list.content.grid_columnconfigure(0,weight=1)
        self.empty=ctk.CTkFrame(main,fg_color=CARD,corner_radius=16,border_width=1,border_color=BORDER)
        label(self.empty,"↓",42,BLUE,"bold").pack(pady=(35,8));label(self.empty,"暂无下载任务",18,TEXT,"bold").pack()
        label(self.empty,"点击新建下载，添加文件链接。",13,MUTED).pack(pady=(4,15));btn(self.empty,"新建下载",self.new_download,True,width=140).pack(pady=(0,35))
        footer=ctk.CTkFrame(main,fg_color="transparent")
        footer.grid(row=4,column=0,sticky="ew",padx=26,pady=(0,13))
        footer.grid_columnconfigure(0,weight=1)
        self.footer=label(footer,self.aria2_status,12,MUTED,anchor="w",justify="left",wraplength=320)
        self.footer.grid(row=0,column=0,sticky="ew")
        self.engine_label=label(footer,"内核启动中",12,MUTED)
        self.engine_label.grid(row=0,column=1,padx=10)
        self.update_button=btn(footer,"检查内核更新",self.check_update,width=112)
        self.update_button.grid(row=0,column=2)
        return main
    def show_aria2(self):
        if self.closing or self.page=="tasks":return
        self._hide_pages()
        if self.task_page is None:self.task_page=self.build_aria2()
        self.task_page.grid(row=0,column=0,sticky="nsew")
        self.page="tasks"
        self.refresh_navigation()
        self.refresh()
    def poll(self):
        self.heartbeat=time.monotonic()
        try:
            if self.worker:
                snap=None
                try:snap=self.worker.snapshots.get_nowait()
                except queue.Empty:pass
                if snap:
                    self.tasks=snap["tasks"];self.directory=snap["directory"];self.threads=snap["threads"];self.ready=snap["ready"];self.version=snap["version"]
                # Only process a bounded number per UI cycle.
                for _ in range(32):
                    try:kind,args=self.worker.events.get_nowait()
                    except queue.Empty:break
                    self.handle_event(kind,args)
                if snap or self.pending:self.refresh()
        except Exception as e:
            self.callback_error(type(e),e,e.__traceback__)
        finally:
            if not self.closing:self.root.after(200,self.poll)
    def handle_event(self,kind,args):
        if kind=="instance_busy":
            self.native_dialog(messagebox.showinfo,"Nexora",args[0],parent=self.root);self.close();return
        if kind=="notice":self.set_aria2_status(args[0]);return
        if kind=="done":self.pending.discard(args[0]);self.refresh();return
        if kind=="added":
            self.add_request=None
            if self.dialog and self.dialog.winfo_exists():self.dialog.destroy()
            self.select_task_filter("all")
            return
        if kind=="batch_added":
            request,summary=args
            if request!=self.add_request:return
            self.add_request=None
            added=summary["added"];parts=[f"已添加 {added} 个任务"]
            for key,title in (("duplicates","重复链接"),("invalid","无效链接"),("existing","已有任务"),("renamed","同名自动重命名")):
                if summary[key]:parts.append(f"{title} {summary[key]} 个")
            if summary["errors"]:parts.append(f"添加失败 {len(summary['errors'])} 个（详情见日志）")
            text=" · ".join(parts);self.set_aria2_status(text)
            if added:
                if self.dialog and self.dialog.winfo_exists():self.dialog.destroy()
                self.select_task_filter("all")
            elif self.add_button and self.add_button.winfo_exists():self.add_button.configure(state="normal")
            if self.page=="tasks" and (not added or any(summary[k] for k in ("duplicates","invalid","existing","renamed","errors"))):
                self.native_dialog(messagebox.showinfo,"批量添加结果",text,parent=self.root)
            return
        if kind=="error":
            request,msg=args;self.pending.discard(request)
            if request==self.add_request:
                self.add_request=None
                if self.add_button and self.add_button.winfo_exists():self.add_button.configure(state="normal")
            self.set_aria2_status("操作失败："+msg)
            self.refresh()
            if self.page=="tasks":self.native_dialog(messagebox.showerror,"操作失败",msg,parent=self.root)
            return
        if kind=="confirm":
            request,url,directory,name,threads=args
            if self.dialog and self.dialog.winfo_exists() and self.native_dialog(messagebox.askyesno,"继续已有下载","发现断点记录，确认来自同一个链接？",parent=self.dialog):
                self.worker.send("add",request,url,directory,name,threads,True)
            else:
                self.add_request=None
                if self.add_button and self.add_button.winfo_exists():self.add_button.configure(state="normal")
    def _hide_pages(self):
        if self.task_page:self.task_page.grid_remove()
        if self.update_dialog and self.update_dialog.winfo_exists():self.update_dialog.destroy()
        if getattr(self,"home_page",None):self.home_page.grid_remove()
        if self.archive_page:self.archive_page.grid_remove()
        if self.hex_page:self.hex_page.grid_remove()
        if self.calculator_page:self.calculator_page.grid_remove()
        if self.log_page:self.log_page.deactivate();self.log_page.grid_remove()
    def bind_tool_menu(self, button, key):
        callback=lambda event:self.show_tool_menu(event,key)
        button.bind("<<ContextMenu>>",callback)
        if self.root.tk.call("tk","windowingsystem")=="aqua":
            button.bind("<Control-Button-1>",callback)
    def show_tool_menu(self, event, key):
        menu=self.favorite_menu
        menu.delete(0,"end")
        action="取消收藏" if key in self.favorites else "收藏"
        menu.add_command(label=action,command=lambda:self.toggle_favorite(key))
        try:self.native_dialog(menu.tk_popup,event.x_root,event.y_root)
        finally:menu.grab_release()
        return "break"
    def toggle_favorite(self, key):
        favorites=self.favorites^{key}
        try:save_state(self.favorites_file,sorted(favorites))
        except OSError as exc:
            self.log.warning("保存收藏失败：%s",exc)
            self.native_dialog(messagebox.showerror,"保存收藏失败",str(exc),parent=self.root)
            return
        self.favorites=favorites
        self.refresh_favorites()
    def refresh_favorites(self):
        for button in self.favorite_buttons.values():button.pack_forget()
        for key,button in self.favorite_buttons.items():
            if key in self.favorites:button.pack(fill="x",padx=14,pady=3)
    def show_home(self):
        self._hide_pages()
        if not getattr(self,"home_page",None):
            self.home_page=ctk.CTkFrame(self.workspace,fg_color=BG,corner_radius=0)
            p=self.home_page;p.grid_columnconfigure(0,weight=1);p.grid_rowconfigure(2,weight=1)
            label(p,"工具首页",28,TEXT,"bold").grid(row=0,column=0,sticky="w",padx=26,pady=(28,18))
            category=ctk.StringVar(value="全部")
            categories=list(dict.fromkeys(item[1] for item in self.tools.values()))
            controls=ctk.CTkSegmentedButton(p,values=["全部",*categories],variable=category,command=lambda _:render())
            controls.grid(row=1,column=0,sticky="w",padx=26,pady=(0,22))
            grid=ctk.CTkFrame(p,fg_color="transparent");grid.grid(row=2,column=0,sticky="nsew",padx=20)
            self.tool_cards={}
            for key,(name,_,action) in self.tools.items():
                image=Image.new("RGBA",(192,192),(0,0,0,0));d=ImageDraw.Draw(image)
                if key=="tasks":
                    d.rounded_rectangle((4,4,188,188),radius=44,fill="#2679E8")
                    d.line((96,44,96,119),fill="white",width=16)
                    d.line([(64,91),(96,123),(128,91)],fill="white",width=16,joint="curve")
                    d.line([(45,133),(45,147),(147,147),(147,133)],fill="white",width=12,joint="curve")
                elif key=="archive":
                    d.rounded_rectangle((4,4,188,188),radius=44,fill="#C78B36")
                    d.rounded_rectangle((47,46,145,150),radius=12,outline="white",width=9)
                    for y in range(55,120,15):
                        d.rounded_rectangle((90 if (y//15)%2 else 98,y,105 if (y//15)%2 else 113,y+8),radius=2,fill="white")
                    d.rounded_rectangle((87,125,115,138),radius=4,outline="white",width=5)
                elif key=="hex":
                    d.rounded_rectangle((4,4,188,188),radius=44,fill="#266D71")
                    d.line([(72,61),(42,96),(72,131)],fill="white",width=10,joint="curve")
                    d.line([(120,61),(150,96),(120,131)],fill="white",width=10,joint="curve")
                    d.line((106,65,86,128),fill="#AFE3D6",width=9)
                else:
                    d.rounded_rectangle((4,4,188,188),radius=44,fill="#6756AE")
                    d.rounded_rectangle((47,37,145,155),radius=14,outline="white",width=9)
                    d.rounded_rectangle((65,57,127,77),radius=5,fill="#DCD5FF")
                    for x in (67,105):
                        for y in (91,121):
                            d.rounded_rectangle((x,y,x+20,y+17),radius=4,fill="white")
                logo=ctk.CTkImage(light_image=image,size=(76,76))
                tile=ctk.CTkButton(grid,text=name,image=logo,compound="top",command=action,
                    width=146,height=146,corner_radius=18,fg_color="transparent",hover_color=CARD,
                    text_color=TEXT,font=font(15,"bold"),border_spacing=12)
                self.bind_tool_menu(tile,key)
                self.tool_cards[key]=tile
            def render():
                for tile in self.tool_cards.values():tile.grid_remove()
                visible=[tile for key,tile in self.tool_cards.items() if category.get() in ("全部",self.tools[key][1])]
                columns=max(1,grid.winfo_width()//164)
                for i,tile in enumerate(visible):tile.grid(row=i//columns,column=i%columns,padx=8,pady=8,sticky="nw")
            grid.bind("<Configure>",lambda _:render())
            render()
        self.home_page.grid(row=0,column=0,sticky="nsew")
        self.page="home";self.refresh_navigation()
    def show_archive(self):
        self._hide_pages()
        if self.archive_page is None:self.archive_page=ArchivePage(self.workspace,self)
        self.archive_page.grid(row=0,column=0,sticky="nsew")
        self.page="archive";self.refresh_navigation()
    def show_hex(self):
        self._hide_pages()
        if self.hex_page is None:self.hex_page=HexPage(self.workspace,self)
        self.hex_page.grid(row=0,column=0,sticky="nsew")
        self.page="hex";self.refresh_navigation()
    def show_calculator(self):
        self._hide_pages()
        if self.calculator_page is None:self.calculator_page=CalculatorPage(self.workspace)
        self.calculator_page.grid(row=0,column=0,sticky="nsew")
        self.calculator_page.focus_set()
        self.page="calculator";self.refresh_navigation()
    def handle_tool_key(self,event):
        if self.page=="calculator":return self.calculator_page.key_pressed(event)
    def refresh_navigation(self):
        for key,button in (*self.favorite_buttons.items(),("home",self.home_nav),("logs",self.log_nav)):
            active=self.page==key
            button.configure(fg_color=SOFT if active else ("#F0F0F3","#39393E"),text_color=BLUE if active else TEXT)
    def select_task_filter(self,key):
        self.filter=key;self.refresh()
    def refresh(self):
        if self.page!="tasks":return
        engine_signature=(self.ready,self.version)
        if engine_signature!=self.engine_signature:
            self.engine_signature=engine_signature
            self.engine_label.configure(text=("● aria2 "+self.version) if self.ready else "内核连接中",text_color=GREEN if self.ready else MUTED)
        counts={"all":len(self.tasks),"running":0,"paused":0,"complete":0,"error":0}
        speed=0
        for t in self.tasks:
            k="running" if t.get("intent")=="run" else t["status"]
            if k in counts:counts[k]+=1
            speed+=t.get("speed",0)
        nav_signature=(self.filter,tuple(counts.items()))
        if nav_signature!=self.nav_signature:
            self.nav_signature=nav_signature
            for k,b in self.nav.items():
                selected=k==self.filter
                b.configure(text=f"{TASK_FILTERS[k]}  {counts[k]}",fg_color=SOFT if selected else "transparent",text_color=BLUE if selected else TEXT)
        summary=f"{counts['all']} 个任务  ·  {counts['running']} 个正在传输  ·  总速度 {human(speed,True)}"
        if self.summary.cget("text")!=summary:self.summary.configure(text=summary)
        visible=[]
        for t in self.tasks:
            k="running" if t.get("intent")=="run" else t["status"]
            if self.filter=="all" or self.filter==k:visible.append(t)
        ids={t["id"] for t in visible}
        for key in list(self.cards):
            if key not in ids:self.cards.pop(key).destroy()
        if visible:
            if self.empty.grid_info():self.empty.grid_remove()
            if not self.list.grid_info():self.list.grid(row=3,column=0,sticky="nsew",padx=20,pady=(0,10))
        elif self.list.grid_info():self.list.grid_remove()
        for i,t in enumerate(visible):
            if t["id"] not in self.cards:self.cards[t["id"]]=TaskCard(self.list.content,self,t)
            card=self.cards[t["id"]];card.t=t
            if card.grid_info().get("row")!=i:card.grid(row=i,column=0,sticky="ew",padx=3,pady=(0,10))
            card.update_card()
        if not visible and not self.empty.grid_info():self.empty.grid(row=3,column=0,sticky="new",padx=23,pady=(5,0))
        self.list._queue_visibility()
    def new_download(self):
        if self.closing or self.page!="tasks":return
        if self.dialog and self.dialog.winfo_exists():self.dialog.focus_force();return
        if self.add_request is not None:return
        d=ctk.CTkToplevel(self.root);self.dialog=d;d.title("新建下载");d.geometry("620x510");d.minsize(560,485);d.configure(fg_color=CARD);d.transient(self.root);d.grab_set()
        pad=ctk.CTkFrame(d,fg_color="transparent");pad.pack(fill="both",expand=True,padx=28,pady=22);pad.grid_columnconfigure(0,weight=1);pad.grid_rowconfigure(2,weight=1)
        label(pad,"新建下载",23,TEXT,"bold",anchor="w").grid(row=0,column=0,columnspan=2,sticky="w",pady=(0,12))
        label(pad,"下载链接（每行一个，也可用空格分隔）",12,MUTED,anchor="w").grid(row=1,column=0,sticky="w")
        u=ClearableTextbox(pad,height=120,corner_radius=10,border_width=1,border_color=BORDER,fg_color=BG,wrap="none",font=font(13),on_change=lambda:update_preview())
        u.grid(row=2,column=0,columnspan=2,sticky="nsew",pady=(5,5))
        linkbar=ctk.CTkFrame(pad,fg_color="transparent");linkbar.grid(row=3,column=0,columnspan=2,sticky="ew",pady=(0,12))
        count=label(linkbar,"支持最多 100 个链接",12,MUTED,anchor="w");count.pack(side="left")
        def paste():
            try:links=self.root.clipboard_get().strip()
            except tk.TclError:pass
            else:u.delete("1.0","end");u.insert("1.0",links)
        btn(linkbar,"粘贴链接",paste,width=90).pack(side="right")
        label(pad,"保存目录",12,MUTED,anchor="w").grid(row=4,column=0,sticky="w")
        f=ClearableEntry(pad,height=38,corner_radius=9,border_width=1,border_color=BORDER);f.insert(0,self.directory);f.grid(row=5,column=0,sticky="ew",pady=(3,10))
        def choose():
            p=self.native_dialog(filedialog.askdirectory,parent=d,initialdir=f.get() or self.directory)
            if p:f.delete(0,"end");f.insert(0,p)
        btn(pad,"选择",choose,width=70).grid(row=5,column=1,padx=(8,0),pady=(3,10))
        label(pad,"文件名（单链接可自定义）",12,MUTED,anchor="w").grid(row=6,column=0,sticky="w")
        n=ClearableEntry(pad,height=36,corner_radius=9,border_width=1,border_color=BORDER,placeholder_text="自动识别");n.grid(row=7,column=0,columnspan=2,sticky="ew",pady=(3,12))
        row=ctk.CTkFrame(pad,fg_color="transparent");row.grid(row=8,column=0,columnspan=2,sticky="ew")
        label(row,"连接数",13).pack(side="left")
        threads=ctk.CTkOptionMenu(row,values=["1","2","4","8","16"],width=70,fg_color=SOFT,button_color=BLUE,text_color=TEXT);threads.set(str(self.threads));threads.pack(side="left",padx=8)
        label(row,"同时下载 3 个任务",11,MUTED).pack(side="left",padx=(0,5))
        def update_preview(event=None):
            raw=u.get("1.0","end-1c")
            try:
                links,duplicates,invalid=parse_links(raw);num=len(links)
                batch=num>1 or duplicates>0 or invalid>0
                detail=f"{num} 个有效链接" if raw.strip() else "支持最多 100 个链接"
                if duplicates:detail+=f" · 重复 {duplicates}"
                if invalid:detail+=f" · 无效 {invalid}"
                count.configure(text=detail,text_color=ORANGE if invalid else MUTED)
                n.configure(state="disabled" if batch else "normal")
                self.add_button.configure(text=f"下载 {num} 个文件" if batch and num else "开始下载",state="normal" if num and not self.add_request else "disabled")
            except ValueError as e:
                count.configure(text=str(e),text_color=ORANGE);self.add_button.configure(state="disabled")
        def submit():
            if not self.worker or self.add_request:return
            raw=u.get("1.0","end-1c")
            try:links,duplicates,invalid=parse_links(raw)
            except ValueError as e:self.native_dialog(messagebox.showerror,"无法添加",str(e),parent=d);return
            if not links:return
            directory=f.get()
            if not directory.strip():
                self.native_dialog(messagebox.showwarning,"缺少保存目录","请选择保存目录。",parent=d)
                f.focus_set();return
            self.add_request=uuid.uuid4().hex;self.add_button.configure(state="disabled")
            if len(links)==1 and not duplicates and not invalid:
                self.worker.send("add",self.add_request,links[0],directory,n.get(),threads.get(),False)
            else:self.worker.send("batch_add",self.add_request,raw,directory,threads.get())
        self.add_button=btn(row,"开始下载",submit,True,width=142);self.add_button.pack(side="right")
        u.bind("<Control-Return>",lambda e:(submit(),"break")[1],add="+")
        if sys.platform=="darwin":u.bind("<Command-Return>",lambda e:(submit(),"break")[1],add="+")
        update_preview();u.focus_set()
        self._link_input=u;self._directory_input=f;self._filename_input=n
    def toggle(self,t):
        if not self.worker or t["id"] in self.pending or self.closing:return
        self.pending.add(t["id"]);self.refresh();self.worker.send("toggle",t["id"])
    def open_folder(self,t):
        p=t["directory"]
        try:
            if sys.platform=="win32":os.startfile(p)
            else:subprocess.Popen(["open" if sys.platform=="darwin" else "xdg-open",p])
        except Exception as e:
            self.log.warning("打开目录失败：%s",e)
            self.native_dialog(messagebox.showerror,"打开失败",str(e),parent=self.root)
    def remove(self,t):
        if not self.worker or t["id"] in self.pending or self.closing:return
        def submit(delete):
            self.pending.add(t["id"]);self.worker.send("remove",t["id"],delete);self.refresh()
        if t["status"]=="complete":
            if self.native_dialog(messagebox.askyesno,"移除记录","移除此任务记录？已完成的文件不会删除。",parent=self.root):submit(False)
            return
        d=ctk.CTkToplevel(self.root);d.title("移除下载任务");d.geometry("530x255");d.resizable(False,False)
        d.configure(fg_color=CARD);d.transient(self.root);d.grab_set()
        pad=ctk.CTkFrame(d,fg_color="transparent");pad.pack(fill="both",expand=True,padx=24,pady=20)
        label(pad,"移除下载任务",21,TEXT,"bold",anchor="w").pack(anchor="w")
        label(pad,t["name"],13,TEXT,anchor="w",wraplength=475,justify="left").pack(anchor="w",pady=(7,5))
        label(pad,"删除缓存会同时清理未完成文件和 .aria2 断点记录。此操作不可撤销。",13,MUTED,wraplength=475,justify="left").pack(anchor="w",pady=(0,16))
        def choose(delete):d.destroy();submit(delete)
        actions=ctk.CTkFrame(pad,fg_color="transparent");actions.pack(side="bottom",fill="x")
        btn(actions,"取消",d.destroy,width=74).pack(side="left")
        ctk.CTkButton(actions,text="删除缓存并移除",command=lambda:choose(True),height=36,width=150,corner_radius=9,fg_color="#D9363E",hover_color="#BA242B",text_color="#FFFFFF",font=font(13,"bold")).pack(side="right")
        btn(actions,"仅移除记录",lambda:choose(False),width=120).pack(side="right",padx=8)
    def show_logs(self):
        if self.page=="logs":return
        if self.log_page is None:self.log_page=LogPage(self.workspace,self)
        self._hide_pages();self.log_page.grid(row=0,column=0,sticky="nsew")
        self.page="logs";self.log_page.activate();self.refresh_navigation()
    def check_update(self):
        if self.checking:return
        if not self.version:self.native_dialog(messagebox.showinfo,"内核","请等待内核启动。",parent=self.root);return
        self.checking=True;self.update_button.configure(state="disabled",text="正在检查…")
        self.set_aria2_status("检查官方 aria2 版本中…")
        self.log.info("Aria2：检查最新稳定版，当前 %s",self.version)
        def work():
            try:
                result=check_release(lambda msg:self.log.info("Aria2：内核更新检查：%s",msg))
                self.log.info("Aria2：检测到公布版本 %s（%s）",result["version"],result["source"])
                self.update_queue.put((True,result))
            except Exception as e:
                self.log.warning("Aria2：内核更新检查失败：%s",e)
                self.update_queue.put((False,"暂时无法获取官方版本，请检查网络或代理后重试。详细原因见运行日志。"))
        threading.Thread(target=work,daemon=True).start();self.root.after(200,self.update_result)
    def update_result(self):
        if self.closing:return
        try:ok,result=self.update_queue.get_nowait()
        except queue.Empty:self.root.after(200,self.update_result);return
        self.checking=False;self.update_button.configure(state="normal",text="检查内核更新")
        if not ok:
            self.set_aria2_status("更新检查未完成 · 内核下载功能不受影响")
            self.show_update_dialog("暂时无法检查更新",f"当前内核：{self.version}\n\n{result}",False);return
        version=result["version"];source=result["source"];confirmed=result["authoritative"]
        self.set_aria2_status(f"官方发布版本：{version} · {source}")
        if needs_update(self.version,version):
            title="发现新版";msg=f"当前版本：{self.version}\n公布版本：{version}\n来源：{source}\n\n请使用包含新版内核的 Nexora 更新。"
        elif confirmed:
            title="已是最新版本";msg=f"当前版本：{self.version}\n官方稳定版：{version}\n来源：{source}"
        else:
            title="已获取官网公布版本";msg=f"当前版本：{self.version}\n官网公布版本：{version}\n\nGitHub 最新发布暂时不可达，无法确认是否存在更高版本。"
        self.show_update_dialog(title,msg,True)
    def show_update_dialog(self,title,msg,show_link):
        # Non-modal custom window: no native nested loop, no blocked heartbeat.
        if self.page!="tasks":return
        if self.update_dialog and self.update_dialog.winfo_exists():self.update_dialog.destroy()
        d=ctk.CTkToplevel(self.root);self.update_dialog=d;d.title("aria2 内核更新");d.geometry("490x285");d.minsize(430,265);d.configure(fg_color=CARD);d.transient(self.root)
        pad=ctk.CTkFrame(d,fg_color="transparent");pad.pack(fill="both",expand=True,padx=24,pady=20)
        label(pad,title,21,TEXT,"bold",anchor="w").pack(anchor="w")
        label(pad,msg,13,MUTED,wraplength=430,justify="left",anchor="w").pack(anchor="w",pady=(10,10))
        actions=ctk.CTkFrame(pad,fg_color="transparent");actions.pack(side="bottom",fill="x")
        btn(actions,"关闭",d.destroy,True,width=85).pack(side="right")
        if show_link:btn(actions,"官方发布页",lambda:webbrowser.open(RELEASES),width=110).pack(side="right",padx=8)
    def close(self):
        if self.closing:return
        self.closing=True;self.watch_stop.set()
        self.app_updates.shutdown()
        if self.log_page:self.log_page.deactivate()
        if self.archive_page:self.archive_page.shutdown()
        if self.hex_page:self.hex_page.shutdown()
        # Hide the desktop immediately; keep the event loop alive until aria2 and
        # state persistence finish. Never detach into an uncontrolled orphan.
        self.log.info("关闭 Nexora，等待后台安全退出")
        try:
            for w in self.root.winfo_children():
                if isinstance(w,ctk.CTkToplevel) and w.winfo_exists():w.withdraw()
            self.root.withdraw()
        except tk.TclError:pass
        if not self.worker:self.log.close();self.root.destroy();return
        self.worker.stop()
        def check():
            if self.worker.stopped.is_set():self.log.close();self.root.destroy()
            else:self.heartbeat=time.monotonic();self.root.after(75,check)
        self.root.after(75,check)
if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]==app_install.APPLY_FLAG:
        sys.exit(app_install.run_installer(sys.argv[2]))
    if len(sys.argv)>2 and sys.argv[1]=="--ui-self-test":
        import json,tempfile
        from unittest.mock import patch
        # The archive fixtures are loopback-only, including on runners with system proxies.
        os.environ["no_proxy"]="127.0.0.1,localhost"
        report={};root=ctk.CTk();root.withdraw()
        store=tempfile.TemporaryDirectory();app=None
        try:
            app=App(root,start_worker=False,store=store.name);root.deiconify();root.update()
            def assert_inset(field, editor):
                root.update_idletasks()
                button=field.clear_button
                assert button.winfo_ismapped()
                assert editor.winfo_x()+editor.winfo_width()<=button.winfo_x()
                assert button.winfo_x()+button.winfo_width()<field.winfo_width()
                assert button.winfo_y()+button.winfo_height()<field.winfo_height()
            assert app.page=="home" and app.home_page.winfo_ismapped()
            assert app.task_page is None
            assert app.log_nav.winfo_ismapped() and app.log_nav.cget("text")=="日志"
            assert app.home_nav.winfo_ismapped() and not any(button.winfo_ismapped() for button in app.favorite_buttons.values())
            context_event=root.event_info("<<ContextMenu>>")[0]
            with patch.object(app.favorite_menu,"tk_popup") as popup:
                app.tool_cards["archive"]._image_label.event_generate(context_event,x=5,y=5)
                popup.assert_called_once()
                assert app.page=="home" and app.favorite_menu.entrycget(0,"label")=="收藏"
                app.favorite_menu.invoke(0)
                root.update()
                assert load_state(app.favorites_file)==["archive"] and app.favorite_buttons["archive"].winfo_ismapped()
                app.favorite_buttons["archive"].invoke()
                root.update()
                assert app.archive_page.winfo_ismapped() and not app.home_page.winfo_ismapped()
                app.favorite_buttons["archive"]._text_label.event_generate(context_event,x=5,y=5)
                assert popup.call_count==2 and app.favorite_menu.entrycget(0,"label")=="取消收藏"
                app.favorite_menu.invoke(0)
                root.update()
                assert app.page=="archive" and load_state(app.favorites_file)==[] and not app.favorite_buttons["archive"].winfo_ismapped()
            report["tool_favorites"]=True
            assert app.task_page is None
            assert app.log_nav.winfo_ismapped() and app.archive_page.url.cget("placeholder_text")=="输入地址"
            app.show_home();root.update();assert not app.archive_page.winfo_ismapped()
            assert len(app.tool_cards)==4 and all(tile.winfo_ismapped() for tile in app.tool_cards.values())
            report["workspace_navigation"]=True;report["tool_icons"]=True
            app.tool_cards["calculator"].invoke();root.update()
            calculator=app.calculator_page
            assert app.page=="calculator" and calculator.master is app.workspace
            assert calculator.winfo_ismapped() and not app.home_page.winfo_ismapped()
            calculator.change_width("QWORD")
            calculator.values["HEX"].set("0xFFFFFFFFFFFFFFFF")
            assert calculator.values["DEC"].get()=="-1"
            assert calculator.values["UDEC"].get()=="18446744073709551615"
            assert len(calculator.bit_buttons)==64 and calculator.bit_buttons[63].cget("text")=="1"
            calculator.bit_buttons[63].invoke()
            assert calculator.values["HEX"].get()=="7FFFFFFFFFFFFFFF"
            calculator.change_width("BYTE")
            calculator.change_mode("BIN")
            assert calculator.keys["F"].cget("state")=="disabled"
            calculator.keys["clear"].invoke()
            calculator.keys["1"].invoke()
            calculator.keys["LSH"].invoke()
            calculator.keys["1"].invoke()
            calculator.keys["="].invoke()
            assert calculator.values["HEX"].get()=="2" and calculator.values["BIN"].get()=="10"
            decimal=calculator.entries["DEC"]
            assert_inset(decimal,decimal._entry)
            decimal.clear_button.invoke()
            assert decimal.get()=="" and not decimal.clear_button.grid_info()
            assert calculator.values["HEX"].get()=="2"
            decimal.insert(0,"3")
            assert calculator.values["HEX"].get()=="3" and decimal.clear_button.grid_info()
            decimal.delete(0,"end");decimal.insert(0,"2")
            with patch.object(calculator,"clipboard_clear"), patch.object(calculator,"clipboard_append") as copy:
                calculator.copy("BIN")
                copy.assert_called_once_with("10")
            calculator.examples_button.invoke()
            assert calculator.examples.grid_info()
            calculator.examples_button.invoke()
            assert not calculator.examples.grid_info()
            app.show_home()
            assert not calculator.winfo_ismapped()
            report["programmer_calculator"]=True
            windows=[widget for widget in root.winfo_children() if isinstance(widget,ctk.CTkToplevel)]
            app.tool_cards["tasks"].invoke();root.update()
            aria2=app.task_page
            assert app.page=="tasks" and not app.home_page.winfo_ismapped()
            assert aria2.winfo_ismapped() and aria2.master is app.workspace and aria2.winfo_toplevel() is root
            assert all(button.master.master is aria2 and button.winfo_ismapped() for button in app.nav.values())
            assert app.engine_label.master.master is aria2 and app.update_button.master.master is aria2
            assert [widget for widget in root.winfo_children() if isinstance(widget,ctk.CTkToplevel)]==windows
            app.show_home()
            app.toggle_favorite("tasks");app.favorite_buttons["tasks"].invoke();root.update()
            assert app.task_page is aria2 and app.page=="tasks" and aria2.winfo_ismapped()
            app.toggle_favorite("tasks")
            report["aria2_in_main_workspace"]=True
            def wait_for(predicate,message,timeout=5):
                deadline=time.monotonic()+timeout
                while time.monotonic()<deadline:
                    root.update()
                    if predicate():return
                    time.sleep(.05)
                raise AssertionError(message)
            wait_for(lambda:bool(app.empty.grid_info()) and not app.list.grid_info(),"Empty list still scrollable")
            report["empty_no_scrollbar"]=True
            app.home_nav.invoke();root.update()
            assert not aria2.winfo_ismapped() and app.home_page.winfo_ismapped() and not app.closing
            with tempfile.TemporaryDirectory() as folder:
                from types import SimpleNamespace
                test_download_ready=threading.Event()
                test_update=app_update.AppRelease("9.0.1","Nexora-9.0.1-test.pkg",4,"0"*64)
                staged_update=Path(folder)/test_update.filename
                def download_for_test(release,directory,progress,cancel):
                    assert release==test_update and directory==app.store/"updates"
                    progress(2,4)
                    if not test_download_ready.wait(5):
                        raise TimeoutError("Test update download did not resume")
                    staged_update.write_bytes(b"test")
                    progress(4,4)
                    return staged_update
                with patch("app_update.check_for_update",return_value=test_update) as check, \
                        patch("app_update.download_update",side_effect=download_for_test) as download:
                    app.app_updates.schedule_startup()
                    try:
                        wait_for(lambda:"50%" in app.app_updates.button.cget("text"),"Startup update did not download")
                    finally:
                        test_download_ready.set()
                    wait_for(lambda:app.app_updates.downloaded==staged_update,"Did not show downloaded update")
                    assert app.app_updates.button.cget("state")=="normal"
                    assert app.app_updates.button.cget("text")=="安装并重启"
                    check.assert_called_once()
                    download.assert_called_once()
                report["automatic_app_update_download"]=True
                test_plan=SimpleNamespace()
                with patch("app_install.prepare_install",return_value=test_plan) as prepare, \
                        patch("app_install.start_installer") as start_installer, patch.object(app,"close") as close:
                    app.app_updates.button.invoke()
                    wait_for(lambda:close.called,"Install button did not hand off to the update helper")
                    prepare.assert_called_once_with(test_update,staged_update,app.store/"updates",app.app_updates.cancel)
                    start_installer.assert_called_once_with(test_plan,app.app_updates.cancel)
                    close.assert_called_once()
                report["install_and_restart_button"]=True
                first_bin=Path(folder)/"A 文件.bin";second_bin=Path(folder)/"B 文件.bin"
                shared=b"\x00"+bytes(range(27))+"文本".encode()+bytes(range(6))
                first_bin.write_bytes(b"ABC"+shared)
                second_bin.write_bytes(b"AZC"+shared+b"!")
                app.show_hex();root.update();hex_page=app.hex_page
                assert app.page=="hex" and hex_page.winfo_ismapped()
                assert not aria2.winfo_ismapped()
                assert hex_page.drop_enabled and hex_page.canvas.bind("<<Drop>>")
                assert hex_page.drop(SimpleNamespace(data=root.tk.call("list",str(first_bin))))=="copy"
                assert len(hex_page.files)==1
                assert hex_page.drop(SimpleNamespace(data=root.tk.call("list",str(first_bin),str(second_bin))))=="copy"
                wait_for(lambda:"仅 B 1 B" in hex_page.diff_status.cget("text"),"Binary comparison did not finish")
                assert "不同 1 B" in hex_page.diff_status.cget("text")
                positions={hex_page.canvas.itemcget(item,"text"):hex_page.canvas.coords(item)
                           for item in hex_page.canvas.find_all() if hex_page.canvas.type(item)=="text"}
                row_a=next(pos for text,pos in positions.items() if text.startswith("41 42 43 00"))
                row_b=next(pos for text,pos in positions.items() if text.startswith("41 5A 43 00"))
                assert row_a[0]<row_b[0] and row_a[1]==row_b[1]
                hex_page.jump_difference(False)
                wait_for(lambda:hex_page.cursor==1,"Could not jump to first difference")
                assert "字节 42" in hex_page.inspector_heading.cget("text")
                hex_page.select_at(SimpleNamespace(x=hex_page.pane_width+hex_page.hex_x+hex_page.cell*3,
                                                   y=hex_page.header_height+hex_page.row_height//2))
                assert hex_page.cursor==1 and "字节 5A" in hex_page.inspector_heading.cget("text")
                hex_page.jump_difference(False)
                wait_for(lambda:hex_page.cursor==first_bin.stat().st_size,"Could not jump to the extra byte")
                assert "字节 21" in hex_page.inspector_heading.cget("text")
                hex_page.view_mode.set("文本",from_button_callback=True)
                displayed=[hex_page.canvas.itemcget(item,"text") for item in hex_page.canvas.find_all()
                           if hex_page.canvas.type(item)=="text"]
                assert displayed.count("UTF-8 文本")==2 and "ASCII" not in displayed,displayed[:12]
                assert displayed.count("文")==2 and displayed.count("本")==2
                assert hex_page.cursor==first_bin.stat().st_size and hex_page.side==1
                hex_page.query.insert(0,"文本");hex_page.search(True)
                wait_for(lambda:hex_page.cursor==31,"Could not find UTF-8 text by byte offset")
                row,column=divmod(hex_page.cursor,hex_page.bytes_per_row)
                hex_page.select_at(SimpleNamespace(x=hex_page.pane_width+hex_page.hex_x+hex_page.cell*column,
                                                   y=hex_page.header_height+hex_page.row_height*(row-hex_page.top_row)+4))
                assert hex_page.cursor==31 and hex_page.side==1 and "字节 E6" in hex_page.inspector_heading.cget("text")
                assert_inset(hex_page.query,hex_page.query._entry)
                hex_page.query.clear_button.invoke()
                assert not hex_page.query.get() and not hex_page.query.clear_button.grid_info()
                hex_page.view_mode.set("Hex",from_button_callback=True)
                assert any(hex_page.canvas.itemcget(item,"text")=="ASCII" for item in hex_page.canvas.find_all()
                           if hex_page.canvas.type(item)=="text")
                hex_page.clear_button.invoke()
                hex_page.query.insert(0,"41 42 43");hex_page.search(False)
                wait_for(lambda:hex_page.cursor==0,"Could not find Hex pattern")
                hex_page.offset.insert(0,"0x10");hex_page.goto_offset()
                assert hex_page.cursor==16
                hex_page.offset.clear_button.invoke()
                assert not hex_page.offset.get() and hex_page.cursor==16
                assert "00000000" in [hex_page.canvas.itemcget(i,"text") for i in hex_page.canvas.find_all()
                                      if hex_page.canvas.type(i)=="text"]
                report["hex_drag_and_bindiff"]=True
                report["hex_side_by_side"]=True
                report["hex_text_view_switch"]=True
                import zipfile
                document_zip=Path(folder)/"docs.zip"
                with zipfile.ZipFile(document_zip,"w") as z:z.writestr("example.txt","hello")
                app.show_archive();archive=app.archive_page;archive.start(str(document_zip),False)
                wait_for(lambda:not archive.busy and len(archive.rows)==1,"Local ZIP listing failed")
                archive.select_all();assert archive.extract_button.cget("state")=="normal"
                target=Path(folder)/"local-output";target.mkdir()
                original_dialog=app.native_dialog
                try:
                    app.native_dialog=lambda function,*args,**kwargs: str(target) if function==filedialog.askdirectory else original_dialog(function,*args,**kwargs)
                    archive.extract_selected()
                    wait_for(lambda:not archive.busy,"Local document extraction did not finish")
                    assert (target/"example.txt").read_text()=="hello"
                finally:app.native_dialog=original_dialog
                report["local_document_saved"]=True
                from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
                import io
                remote_data=io.BytesIO()
                # One response is enough to test progress within a response.
                # The archive unit tests separately cover multi-range transfers.
                firmware_payload=b"diagnostic"*131072
                small_payload=b"x"*331
                with zipfile.ZipFile(remote_data,"w") as z:
                    z.writestr("0007",small_payload)
                    z.writestr("unselected.im4p", b"x"*2048, compress_type=zipfile.ZIP_DEFLATED)
                    unselected_size=z.getinfo("unselected.im4p").compress_size
                    z.writestr("Firmware/diags.img4",firmware_payload)
                    firmware_end=remote_data.tell()
                firmware_start=firmware_end-len(firmware_payload)
                payload=remote_data.getvalue()
                firmware_requested=threading.Event()
                send_firmware_part=threading.Event()
                resume_firmware=threading.Event()
                zip_request_pending=threading.Event()
                release_zip_response=threading.Event()
                import tarfile
                tar_data=io.BytesIO()
                with tarfile.open(fileobj=tar_data,mode="w:gz") as tar:
                    for name,content in (("./Docs/a.bin",b"binary"),("./second.txt",b"text")):
                        member=tarfile.TarInfo(name);member.size=len(content)
                        tar.addfile(member,io.BytesIO(content))
                tar_payload=tar_data.getvalue()
                tar_ranges=[]
                class RangeHandler(BaseHTTPRequestHandler):
                    def log_message(self,*args):pass
                    def do_GET(self):
                        if self.path=="/blocked.zip":
                            zip_request_pending.set()
                            release_zip_response.wait(15)
                            self.send_error(503)
                            return
                        try:
                            start,end=map(int,self.headers["Range"].removeprefix("bytes=").split("-"))
                            if not 0<=start<=end<len(payload):raise ValueError()
                        except (KeyError,ValueError):self.send_error(416);return
                        self.send_response(206)
                        self.send_header("Content-Range",f"bytes {start}-{end}/{len(payload)}")
                        self.send_header("Content-Length",str(end-start+1))
                        self.send_header("ETag",'"test"');self.end_headers()
                        if start==firmware_start and end-start>=256*1024:
                            firmware_requested.set()
                            if not send_firmware_part.wait(8):return
                            split=start+256*1024
                            self.wfile.write(payload[start:split]);self.wfile.flush()
                            if not resume_firmware.wait(8):return
                            start=split
                        self.wfile.write(payload[start:end+1])
                with ThreadingHTTPServer(("127.0.0.1",0),RangeHandler) as server:
                    server_thread=threading.Thread(target=server.serve_forever,daemon=True);server_thread.start()
                    try:
                        origin=f"http://127.0.0.1:{server.server_port}"
                        url=f"{origin}/remote.zip"
                        blocked_readers=[]
                        from archive_reader import list_remote_archive
                        def blocked_read(*args,**kwargs):
                            blocked_readers.append(threading.current_thread())
                            return list_remote_archive(*args,**kwargs)
                        with patch("pzbflow.list_remote_archive",side_effect=blocked_read):
                            archive.url.insert(0,f"{origin}/blocked.zip")
                            archive.remote_button.invoke()
                            wait_for(zip_request_pending.is_set,"Remote ZIP did not reach the stalled request")
                        archive.cancel_button.invoke()
                        wait_for(lambda:not archive.busy,"Cancel waited for the stalled ZIP response",timeout=1)
                        assert not archive.progress.grid_info() and not archive.cancel_button.grid_info()
                        assert archive.status.cget("text")=="已取消解析"
                        assert archive.remote_button.cget("state")==archive.local_button.cget("state")=="normal"
                        archive.url.delete(0,"end")
                        archive.start(url,True)
                        wait_for(lambda:not archive.busy and len(archive.rows)==3,"Remote ZIP listing failed")
                        listing_status=archive.status.cget("text")
                        release_zip_response.set()
                        wait_for(lambda:not blocked_readers[0].is_alive(),"Cancelled ZIP reader did not exit")
                        assert archive.remote_source==url and len(archive.rows)==3
                        assert archive.status.cget("text")==listing_status
                        report["pzb_cancel_stalled_remote_read"]=True
                        archive.set_directory("Firmware")
                        assert len(archive.tree.get_children())==1
                        archive.set_directory("missing")
                        assert not archive.tree.get_children()
                        archive.set_directory("")
                        first, second, third=archive.tree.get_children()
                        assert archive.tree.set(first,"size")=="331 B"
                        assert archive.tree.set(second,"size")=="2.00 KB"
                        assert archive.tree.set(second,"compressed")==f"{unselected_size} B"
                        assert archive.tree.set(third,"size")==archive.tree.set(third,"compressed")=="1.25 MB"
                        archive.tree.selection_set(first,third)
                        root.update()
                        assert archive.selected_paths()==["0007","Firmware/diags.img4"]
                        assert archive.extract_button.cget("text")=="下载所选"
                        assert archive.extract_button.cget("state")=="normal"
                        assert not archive.preserve_checkbox.get()
                        remote_target=Path(folder)/"remote-output";remote_target.mkdir()
                        try:
                            app.native_dialog=lambda function,*args,**kwargs: str(remote_target) if function==filedialog.askdirectory else original_dialog(function,*args,**kwargs)
                            archive.extract_button.invoke()
                            assert archive.tree.set(first,"download")=="等待下载"
                            assert archive.tree.set(third,"download")=="等待下载"
                            wait_for(lambda:firmware_requested.is_set() and archive.tree.set(first,"download")=="已完成",
                                     "Small file did not finish before the next response")
                            small_progress=archive.file_progress_label.cget("text")
                            assert archive.file_progress.get()==1,small_progress
                            assert "0007" in small_progress and "331 B / 331 B · 100%" in small_progress,small_progress
                            send_firmware_part.set()
                            wait_for(lambda:0<archive.file_progress.get()<1 and "diags.img4" in archive.file_progress_label.cget("text"),
                                     "Partial HTTP response did not update file progress")
                            resume_firmware.set()
                            try:
                                wait_for(lambda:not archive.busy,"Remote ZIP download did not finish",timeout=25)
                            except AssertionError:
                                report["zip_download_status"]=archive.status.cget("text")
                                report["zip_file_progress"]=archive.file_progress_label.cget("text")
                                faulthandler.dump_traceback()
                                raise
                            assert {p.name:p.read_bytes() for p in remote_target.iterdir()}=={
                                "0007":small_payload, "diags.img4":firmware_payload,
                            }
                            assert archive.tree.set(third,"download")=="已完成"
                            assert archive.current_download.grid_info() and archive.file_progress.get()==1
                            archive.set_directory("Firmware")
                            firmware_row,=archive.tree.get_children()
                            assert archive.tree.set(firmware_row,"download")=="已完成"
                        finally:
                            send_firmware_part.set()
                            resume_firmware.set()
                            app.native_dialog=original_dialog
                    finally:
                        release_zip_response.set()
                        server.shutdown();server_thread.join()
                report["remote_pzb_get_saved"]=True
                report["remote_per_file_progress"]=True
                report["pzb_size_units"]=True
                class TarHandler(BaseHTTPRequestHandler):
                    def log_message(self,*args):pass
                    def do_GET(self):
                        tar_ranges.append(self.headers.get("Range"))
                        self.send_response(200)
                        self.send_header("Content-Length",str(len(tar_payload)))
                        self.end_headers()
                        self.wfile.write(tar_payload)
                with ThreadingHTTPServer(("127.0.0.1",0),TarHandler) as server:
                    server_thread=threading.Thread(target=server.serve_forever,daemon=True);server_thread.start()
                    try:
                        archive.start(f"http://127.0.0.1:{server.server_port}/sample.tar.gz?fixture=1",True)
                        try:
                            wait_for(lambda:not archive.busy,"Remote TAR listing timed out",timeout=25)
                        except AssertionError:
                            report["tar_requests"]=tar_ranges
                            report["tar_listing_status"]=archive.status.cget("text")
                            faulthandler.dump_traceback()
                            raise
                        assert archive.remote_source and archive.status.cget("text").startswith("预览完成"), archive.status.cget("text")
                        assert tar_ranges==[None]
                        assert [row[0] for row in archive.rows]==["Docs/","Docs/a.bin","second.txt"]
                        assert archive.tree.cget("displaycolumns")==("path","size")
                        archive.tree.selection_set(archive.tree_items["Docs/"][0],archive.tree_items["second.txt"][0])
                        root.update()
                        assert archive.extract_button.cget("text")=="提取所选" and archive.extract_button.cget("state")=="normal"
                        archive.preserve_checkbox.select()
                        tar_target=Path(folder)/"tar-output";tar_target.mkdir()
                        try:
                            app.native_dialog=lambda function,*args,**kwargs: str(tar_target) if function==filedialog.askdirectory else original_dialog(function,*args,**kwargs)
                            archive.extract_button.invoke()
                            wait_for(lambda:not archive.busy,"Streaming TAR extraction failed",timeout=25)
                            assert (tar_target/"Docs"/"a.bin").read_bytes()==b"binary"
                            assert (tar_target/"second.txt").read_bytes()==b"text"
                            assert archive.tree.set(archive.tree_items["Docs/a.bin"][0],"download")=="已完成"
                            assert archive.file_progress.get()==1 and tar_ranges==[None,None]
                        finally:app.native_dialog=original_dialog
                    finally:server.shutdown();server_thread.join()
                local_tar=Path(folder)/"sample.TGZ";local_tar.write_bytes(tar_payload)
                archive.start(str(local_tar),False)
                wait_for(lambda:not archive.busy and archive.tar_mode,"Local TGZ listing failed")
                assert archive.local_source==str(local_tar) and archive.remote_source is None
                report["local_and_remote_tar"]=True
                next_url="https://example.invalid/another.tar.gz"
                assert not archive.url.clear_button.grid_info()
                archive.url.insert(0,next_url)
                assert_inset(archive.url,archive.url._entry)
                archive.url.clear_button.invoke()
                assert archive.url.get()=="" and archive.local_source==str(local_tar) and archive.rows
                assert not archive.url.clear_button.grid_info()
                archive.term.insert(0,"second.txt");archive.render()
                assert set(archive.tree_items)=={"second.txt"}
                archive.term.clear_button.invoke()
                wait_for(lambda:len(archive.tree_items)==3,"Clearing the search did not restore the preview")
                archive.set_directory("Docs")
                assert set(archive.tree_items)=={"Docs/a.bin"}
                archive.path_entry.clear_button.invoke()
                wait_for(lambda:len(archive.tree_items)==3,"Clearing the path did not return to the root")
                archive.url.insert(0,next_url)
                archive.set_directory("Docs")
                archive.clear_preview_button.invoke()
                assert archive.url.get()==next_url and not archive.path_entry.get()
                assert not archive.rows and not archive.tree.get_children() and archive.local_source is None
                assert archive.extract_button.cget("state")=="disabled"
                long_path="folder/"+("很长的路径segment/"*28)+"file.bin"
                def pending_preview(source,cancel,opened,found,progress,*connection):
                    assert source==next_url
                    opened((10000,'"test"',None))
                    found([(long_path,7,None,False),("short.txt",3,None,False)])
                    if not cancel.wait(10):raise TimeoutError("Preview was not stopped")
                    found([("late.txt",1,None,False)])
                    raise InterruptedError("已取消")
                with patch("pzbflow.preview_remote_tar",side_effect=pending_preview):
                    archive.start(next_url,True)
                    wait_for(lambda:long_path in archive.tree_items,"Streaming preview did not show its first results")
                    width=archive.tree.column("path","width")
                    assert width>=archive.path_font.measure(long_path) and archive.tree.xview()[1]<1
                    archive.tree.xview_moveto(1)
                    assert archive.tree.xview()[1]==1
                    archive.term.insert(0,"short.txt");archive.render();root.update_idletasks()
                    assert archive.tree.column("path","width")<width and archive.tree.xview()[0]==0
                    archive.term.delete(0,"end");archive.render()
                    archive.cancel_button.invoke()
                    assert not archive.busy and archive.preview_incomplete
                    assert archive.remote_source==next_url and set(archive.tree_items)=={long_path,"short.txt"}
                    assert archive.status.cget("text").startswith("预览已停止")
                    archive.start(next_url,True)
                    wait_for(lambda:long_path in archive.tree_items,"Could not restart the TAR preview")
                    archive.clear_preview_button.invoke()
                    assert not archive.busy
                    assert not archive.rows and not archive.tree.get_children() and archive.remote_source is None
                    assert archive.status.cget("text")=="等待解析" and archive.url.get()==next_url
                report["pzb_clear_and_auto_width"]=True
                archive.tree.selection_remove(*archive.tree.selection());root.update()
                assert archive.extract_button.cget("state")=="disabled"
                assert archive.upstream_button.cget("text")=="检查 pzb 更新"
                report["pzb_directory_navigation"]=True
                report["local_document_selection"]=True
                app.show_aria2();app.select_task_filter("all")
                t=new_task("https://example.invalid/sample.iso",folder,"sample.iso",16)
                app.tasks=[t];app.refresh()
                wait_for(lambda:bool(app.list.grid_info()) and not app.list.scrollbar_visible and not app.list._scrollbar.grid_info(),"Scrollbar visible for one task")
                report["single_task_no_scrollbar"]=True
                card=app.cards[t["id"]]
                assert card.action.cget("text")=="暂停"
                t.update(intent="pause",status="paused",done=16,total=100)
                app.refresh();root.update_idletasks()
                assert card.action.cget("text")=="继续"
                assert card.percent.cget("text")=="16.0%"
                app.tasks=[new_task(f"https://example.invalid/file{i}.iso",folder,f"file{i}.iso",16) for i in range(14)]
                app.refresh()
                wait_for(lambda:app.list.scrollbar_visible and bool(app.list._scrollbar.grid_info()),"Overflow scrollbar did not appear")
                app.list._parent_canvas.yview_moveto(1)
                wait_for(lambda:app.list._parent_canvas.yview()[1]>.99,"Scroll to bottom failed")
                report["overflow_scrollbar"]=True
                app.tasks=[t];app.refresh()
                wait_for(lambda:not app.list.scrollbar_visible and not app.list._scrollbar.grid_info(),"Scrollbar still visible after shrinking list")
                report["shrinking_hides_scrollbar"]=True
                app.nav["complete"].invoke()
                wait_for(lambda:bool(app.empty.grid_info()) and not app.list.grid_info(),"Filtered empty list still scrollable")
                report["filtered_empty_no_scrollbar"]=True
                app.select_task_filter("all")
                card=app.cards[t["id"]]
                app.new_download();root.update()
                assert app.dialog.master is root
                links=app._link_input
                name=app._filename_input
                directory=app._directory_input
                assert_inset(directory,directory._entry)
                saved_directory=directory.get()
                directory.clear_button.invoke()
                assert not directory.get() and not directory.clear_button.grid_info()
                directory.insert(0,saved_directory)
                name.insert(0,"sample.iso")
                assert_inset(name,name._entry)
                app._link_input.insert("1.0","https://example.invalid/a.iso\nhttps://example.invalid/b.iso")
                root.update()
                assert_inset(links,links._textbox)
                assert app.add_button.cget("text")=="下载 2 个文件"
                assert name.cget("state")=="disabled" and not name.clear_button.grid_info()
                links.clear_button.invoke();root.update()
                assert not links.get("1.0","end-1c") and not links.clear_button.grid_info()
                assert app.add_button.cget("state")=="disabled"
                assert app.add_button.cget("text")=="开始下载"
                assert name.cget("state")=="normal" and name.clear_button.grid_info()
                name.clear_button.invoke()
                assert not name.get() and not name.clear_button.grid_info()
                links.insert("1.0","\n".join(f"https://example.invalid/{i}.iso" for i in range(40)))
                wait_for(links._y_scrollbar.winfo_ismapped,"Multiline link scrollbar did not appear")
                try:
                    ctk.set_widget_scaling(1.25)
                    root.update()
                    assert_inset(links,links._textbox)
                    assert links.clear_button.winfo_x()+links.clear_button.winfo_width()<=links._y_scrollbar.winfo_x()
                    assert not name.clear_button.winfo_ismapped()
                finally:
                    ctk.set_widget_scaling(1)
                    root.update()
                report["inset_text_clear_controls"]=True
                app.dialog.destroy();report["batch_dialog"]=True
                app.show_home()
                t.update(done=24)
                app.refresh()
                assert card.percent.cget("text")=="16.0%"
                app.app_updates.downloaded=None
                with patch("app_update.check_for_update",side_effect=OSError("测试网络异常 https://example.org/a?secret=abc")):
                    app.app_updates.start()
                    wait_for(lambda:app.app_updates.button.cget("text")=="更新失败 · 重试","Update failure did not appear")
                (app.store/"logs/hang.log").write_text("test diagnostic",encoding="utf-8")
                before_windows=[w for w in root.winfo_children() if isinstance(w,ctk.CTkToplevel)]
                app.show_home();app.log_nav.invoke();log_page=app.log_page
                wait_for(lambda:log_page.winfo_ismapped() and not app.task_page.winfo_ismapped(),"Log view not in main window")
                wait_for(lambda:log_page.displayed_source=="应用日志","Log page failed to read app.log")
                for text in ("Nexora v"+VERSION+" 启动","应用更新：检查版本失败","测试网络异常",
                             "Pzb：解析完成","Pzb：已保存","Hex：对比完成"):
                    assert text in log_page.current,text
                assert "secret=abc" not in log_page.current
                assert not any(button.winfo_ismapped() for button in app.nav.values())
                assert [w for w in root.winfo_children() if isinstance(w,ctk.CTkToplevel)]==before_windows
                log_page.auto.set(False);log_page.select_source("卡顿诊断")
                wait_for(lambda:log_page.displayed_source=="卡顿诊断" and "test diagnostic" in log_page.current,"Log source selection failed")
                app.show_aria2()
                wait_for(lambda:aria2.winfo_ismapped() and not log_page.winfo_ismapped(),"Aria2 failed to replace the main panel")
                assert app.task_page is aria2 and app.cards[t["id"]] is card
                assert card.percent.cget("text")=="24.0%"
                assert not log_page.active and log_page._job is None
                app.show_logs();assert app.log_page is log_page and not log_page.auto.get()
                app.show_home();report["integrated_log_page"]=True;report["log_refresh_suspends_when_hidden"]=True
                def simulated_modal():
                    assert app.modal_depth==1
                    raise ValueError("simulated native dialog error")
                try:app.native_dialog(simulated_modal)
                except ValueError:pass
                assert app.modal_depth==0
                app.show_aria2()
                app.show_update_dialog("版本检测结果","测试版本",True);root.update_idletasks()
                assert app.update_dialog.master is root and app.update_dialog.grab_current() is None
                app.show_home()
                assert not app.update_dialog.winfo_exists()
                report["modal_watchdog_guard"]=True;report["nonblocking_update_result"]=True
                class SlowShutdown:
                    def __init__(self):
                        self.stopped=threading.Event()
                    def stop(self):pass
                app.worker=SlowShutdown()
                started=time.monotonic();app.close();root.update_idletasks()
                assert root.state()=="withdrawn" and time.monotonic()-started<1.0 and not app.worker.stopped.is_set()
                report["instant_window_hide"]=True
            report.update(ok=True,pause_resume_controls=True,log_viewer=True)
        except Exception as e:
            report.update(ok=False,error=repr(e),traceback=traceback.format_exc())
            try:report["geometry"]={"canvas_h":app.list._parent_canvas.winfo_height(),"content_req_h":app.list.content.winfo_reqheight(),"content_h":app.list.content.winfo_height(),"yview":app.list._parent_canvas.yview(),"region":str(app.list._parent_canvas.cget("scrollregion")),"bar_visible":app.list.scrollbar_visible}
            except Exception:pass
        finally:
            Path(sys.argv[2]).write_text(json.dumps(report,indent=2),encoding="utf-8")
            if app:app.log.close()
            root.destroy()
            store.cleanup()
        sys.exit(0 if report.get("ok") else 1)
    startup = None
    if len(sys.argv)==3 and sys.argv[1] in (app_install.READY_FLAG,app_install.RESULT_FLAG):
        try:
            startup=app_install.startup_plan(sys.argv[1],sys.argv[2])
        except (OSError,ValueError):
            pass
    root=ctk.CTk();app=App(root,store=startup.state.parent.parent if startup else None)
    if startup and sys.argv[1]==app_install.READY_FLAG:
        def notify_installer():
            if app.worker and not app.worker.stopped.is_set():
                if app.worker.lock.file is None:
                    root.after(100,notify_installer)
                else:
                    app_install.acknowledge_startup(startup.state)
                    app.log.info("应用更新：v%s 已启动", VERSION)
        root.after(250,notify_installer)
    elif startup and sys.argv[1]==app_install.RESULT_FLAG:
        result=app_install.result_message(startup.state)
        if result:
            app.log.warning("应用更新：恢复原版本 v%s，安装失败原因：%s",VERSION,result)
            root.after(100,lambda:app.native_dialog(messagebox.showwarning,"更新未完成",result,parent=root))
    try:root.mainloop()
    finally:app.log.close()
