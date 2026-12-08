"""Pzb desktop page."""
import queue, threading, re, json
from tkinter import filedialog, ttk, messagebox
from pathlib import Path
from urllib.parse import urlsplit
import customtkinter as ctk
from archive_reader import list_archive, list_remote_archive, filter_entries, filter_directory
from engine import human
from pzb_release import check_latest
from local_documents import extract_documents, selected_documents
from remote_archive import download_remote_files, selected_remote_files

ARCHIVE_COLUMNS = ("path", "size", "compressed")

class ArchivePage(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent", corner_radius=0)
        self.app=app; self.rows=[]; self.result=queue.Queue(); self.busy=False; self.closed=False; self.job=None; self.local_source=None; self.remote_source=None; self.last_directory=str(Path.home()/"Downloads"); self.cancel=threading.Event(); self.extraction=queue.Queue();self.upstream_results=queue.Queue();self.checking_upstream=False;self.upstream_build=None;self.credentials=None;self.ca_file=None;self.connection_dialog=None;self.connection_origin=None
        self.remote_version = None
        self.tree_paths = {}
        self.tree_items = {}
        self.download_status = {}
        self.version_file=self.app.store/"pzb-upstream.json"
        try:self.upstream_build=int(json.loads(self.version_file.read_text(encoding="utf-8"))["build"])
        except (OSError,ValueError,KeyError,TypeError):pass
        self.grid_columnconfigure(0,weight=1); self.grid_rowconfigure(5,weight=1)
        header=ctk.CTkFrame(self,fg_color="transparent")
        header.grid(row=1,column=0,sticky="ew",padx=26,pady=(26,12))
        ctk.CTkLabel(header,text="Pzb",font=ctk.CTkFont(size=28,weight="bold")).pack(side="left")
        self.upstream_button=ctk.CTkButton(header,text="检查 pzb 更新",width=122,command=self.check_upstream)
        self.upstream_button.pack(side="right")
        source=ctk.CTkFrame(self,fg_color="transparent")
        source.grid(row=2,column=0,sticky="ew",padx=26,pady=4);source.grid_columnconfigure(0,weight=1)
        self.url=ctk.CTkEntry(source,placeholder_text="输入地址")
        self.url.grid(row=0,column=0,sticky="ew",padx=(0,8))
        self.remote_button=ctk.CTkButton(source,text="解析",width=74,command=lambda:self.start(self.url.get().strip(),True))
        self.remote_button.grid(row=0,column=1,padx=4)
        self.local_button=ctk.CTkButton(source,text="本地 ZIP",width=90,command=self.open_local)
        self.local_button.grid(row=0,column=2)
        ctk.CTkButton(source,text="连接设置",width=86,command=self.connection_settings).grid(row=0,column=3,padx=(8,0))
        search=ctk.CTkFrame(self,fg_color="transparent")
        search.grid(row=3,column=0,sticky="ew",padx=26,pady=(12,8));search.grid_columnconfigure(0,weight=1)
        self.term=ctk.CTkEntry(search,placeholder_text="搜索文件名称或完整路径")
        self.term.grid(row=0,column=0,sticky="ew");self.term.bind("<KeyRelease>",lambda _:self.schedule_render())
        self.regex=ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(search,text="正则",variable=self.regex,command=self.schedule_render,width=72).grid(row=0,column=1,padx=(12,0))
        path_row=ctk.CTkFrame(self,fg_color="transparent")
        path_row.grid(row=4,column=0,sticky="ew",padx=26,pady=(4,8));path_row.grid_columnconfigure(1,weight=1)
        ctk.CTkButton(path_row,text="上一级",width=70,command=self.parent_directory).grid(row=0,column=0,padx=(0,8))
        self.path_entry=ctk.CTkEntry(path_row,placeholder_text="目录路径（留空为根目录）")
        self.path_entry.grid(row=0,column=1,sticky="ew");self.path_entry.bind("<Return>",lambda _:self.render())
        ctk.CTkButton(path_row,text="浏览",width=68,command=self.render).grid(row=0,column=2,padx=6)
        self.recursive=ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(path_row,text="含子目录",variable=self.recursive,command=self.render).grid(row=0,column=3,padx=(4,0))
        frame=ctk.CTkFrame(self,fg_color="transparent")
        frame.grid(row=5,column=0,sticky="nsew",padx=26,pady=4)
        frame.grid_columnconfigure(0,weight=1);frame.grid_rowconfigure(0,weight=1)
        self.tree=ttk.Treeview(frame,columns=(*ARCHIVE_COLUMNS,"download"),displaycolumns=ARCHIVE_COLUMNS,show="headings",selectmode="extended")
        for k,t,w in (("path","文件路径",390),("size","原始大小",100),("compressed","压缩大小",100),("download","下载进度",100)):
            self.tree.heading(k,text=t);self.tree.column(k,width=w,minwidth=70,stretch=k=="path")
        self.tree.grid(row=0,column=0,sticky="nsew")
        self.tree.bind("<Double-1>",self.enter_directory)
        self.tree.bind("<<TreeviewSelect>>",lambda _:self.update_selection())
        self.tree.bind("<Command-a>",self.select_all)
        self.tree.bind("<Control-a>",self.select_all)
        scrollbar=ttk.Scrollbar(frame,orient="vertical",command=self.tree.yview)
        scrollbar.grid(row=0,column=1,sticky="ns");self.tree.configure(yscrollcommand=scrollbar.set)
        hbar=ttk.Scrollbar(frame,orient="horizontal",command=self.tree.xview)
        hbar.grid(row=1,column=0,sticky="ew");self.tree.configure(xscrollcommand=hbar.set)
        bottom=ctk.CTkFrame(self,fg_color="transparent")
        bottom.grid(row=6,column=0,sticky="ew",padx=26,pady=(8,16));bottom.grid_columnconfigure(0,weight=1)
        self.status=ctk.CTkLabel(bottom,text="等待解析",anchor="w",text_color="gray")
        self.status.grid(row=0,column=0,sticky="ew")
        ctk.CTkButton(bottom,text="全选",width=65,command=self.select_all).grid(row=0,column=1,padx=4)
        ctk.CTkButton(bottom,text="复制路径",width=90,command=self.copy_path).grid(row=0,column=2,padx=4)
        self.extract_button=ctk.CTkButton(bottom,text="本地解压",width=106,command=self.extract_selected,state="disabled")
        self.extract_button.grid(row=0,column=3,padx=(4,0))
        self.cancel_button=ctk.CTkButton(bottom,text="取消",width=66,command=self.cancel_extraction)
        self.cancel_button.grid(row=0,column=4,padx=(8,0));self.cancel_button.grid_remove()
        self.progress=ctk.CTkProgressBar(self);self.progress.set(0)
        self.current_download = ctk.CTkFrame(self, fg_color="transparent")
        self.current_download.grid_columnconfigure(0, weight=1)
        self.file_progress_label = ctk.CTkLabel(self.current_download, text="", anchor="w")
        self.file_progress_label.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.file_progress = ctk.CTkProgressBar(self.current_download)
        self.file_progress.grid(row=1, column=0, sticky="ew")
        self.preserve_structure=ctk.BooleanVar(value=True)
        self.remote_preserve_structure=ctk.BooleanVar(value=False)
        self.preserve_checkbox=ctk.CTkCheckBox(bottom,text="保留目录结构",variable=self.preserve_structure)
        self.preserve_checkbox.grid(row=1,column=0,columnspan=5,sticky="w",pady=(9,0));self.preserve_checkbox.grid_remove()
    def connection_settings(self):
        if self.connection_dialog and self.connection_dialog.winfo_exists():
            self.connection_dialog.lift();return
        d=ctk.CTkToplevel(self.app.root);self.connection_dialog=d;d.title("Pzb · 连接设置");d.geometry("475x325");d.transient(self.app.root)
        content=ctk.CTkFrame(d,fg_color="transparent");content.pack(fill="both",expand=True,padx=22,pady=16)
        ctk.CTkLabel(content,text="HTTPS 身份认证",font=ctk.CTkFont(size=18,weight="bold")).pack(anchor="w",pady=(0,10))
        user=ctk.CTkEntry(content,placeholder_text="用户名（可选）");user.pack(fill="x",pady=4)
        password=ctk.CTkEntry(content,placeholder_text="密码",show="•");password.pack(fill="x",pady=4)
        if self.credentials:user.insert(0,self.credentials[0]);password.insert(0,self.credentials[1])
        ca=[self.ca_file]
        ca_label=ctk.CTkLabel(content,text=Path(ca[0]).name if ca[0] else "使用系统信任链",anchor="w")
        ca_label.pack(fill="x",pady=(8,2))
        actions=ctk.CTkFrame(content,fg_color="transparent");actions.pack(fill="x",pady=4)
        def choose_ca():
            f=self.app.native_dialog(filedialog.askopenfilename,parent=d,title="选择可信 CA 证书",filetypes=[("PEM 证书","*.pem"),("证书","*.crt"),("所有文件","*")])
            if f:ca[0]=f;ca_label.configure(text=Path(f).name)
        def clear_ca():ca[0]=None;ca_label.configure(text="使用默认信任链")
        ctk.CTkButton(actions,text="选择 CA 证书",command=choose_ca,width=118).pack(side="left")
        ctk.CTkButton(actions,text="清除",command=clear_ca,width=65).pack(side="left",padx=8)
        ctk.CTkLabel(content,text="凭据仅保存在本次会话；始终验证 HTTPS 证书",text_color="gray").pack(anchor="w",pady=(6,8))
        def save():
            u=user.get().strip()
            if ":" in u or (password.get() and not u):
                self.app.native_dialog(messagebox.showwarning,"设置无效","请输入有效的用户名。",parent=d);return
            origin=None
            if u or ca[0]:
                try:
                    parsed=urlsplit(self.url.get().strip())
                    if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password:raise ValueError()
                    origin=(parsed.hostname.lower(),parsed.port or 443)
                except ValueError:
                    self.app.native_dialog(messagebox.showwarning,"设置无效","请先输入对应的 HTTPS ZIP 地址。",parent=d);return
            self.credentials=(u,password.get()) if u else None;self.ca_file=ca[0];self.connection_origin=origin;d.destroy()
        ctk.CTkButton(content,text="保存",command=save,width=90).pack(anchor="e")
    def check_upstream(self):
        if self.checking_upstream or self.closed:return
        self.checking_upstream=True;self.upstream_button.configure(state="disabled",text="正在检查…")
        self.app.log.info("Pzb：检查上游版本")
        def work():
            try:self.upstream_results.put((True,check_latest()))
            except Exception as exc:self.upstream_results.put((False,str(exc)))
        threading.Thread(target=work,daemon=True,name="PzbReleaseCheck").start()
        self.after(150,self.poll_upstream)
    def poll_upstream(self):
        if self.closed:return
        try:ok,result=self.upstream_results.get_nowait()
        except queue.Empty:self.after(150,self.poll_upstream);return
        self.checking_upstream=False;self.upstream_button.configure(state="normal",text="检查 pzb 更新")
        if not ok:
            self.app.log.warning("Pzb：上游版本检查失败：%s",result)
            self.app.native_dialog(messagebox.showwarning,"pzb 更新检测失败",str(result)[:1600],parent=self.app.root)
            return
        previous=self.upstream_build;self.upstream_build=result
        self.app.log.info("Pzb：上游版本 Build %s",result)
        try:
            self.version_file.parent.mkdir(parents=True,exist_ok=True)
            self.version_file.write_text(json.dumps({"build":result}),encoding="utf-8")
        except OSError as exc:self.app.log.warning("Pzb：保存上游版本记录失败：%s",exc)
        title="发现 pzb 上游新版本" if previous is not None and result>previous else "pzb 版本检查结果"
        self.app.native_dialog(messagebox.showinfo,title,f"上游稳定版 Build {result}",parent=self.app.root)
    def set_directory(self,path):
        self.path_entry.delete(0,"end");self.path_entry.insert(0,path);self.render()
    def parent_directory(self):
        path=self.path_entry.get().strip().strip("/")
        self.set_directory(path.rsplit("/",1)[0] if "/" in path else "")
    def enter_directory(self,event):
        item=self.tree.identify_row(event.y)
        path=self.tree_paths.get(item, "")
        if path.endswith("/"):self.set_directory(path)
    def select_all(self,event=None):
        self.tree.selection_set(*self.tree.get_children())
        self.update_selection()
        return "break"
    def selected_paths(self):
        return [self.tree_paths[item] for item in self.tree.selection()]
    def update_selection(self):
        selected=self.selected_paths()
        names=selected_documents(self.rows,selected) if self.local_source else selected_remote_files(self.rows,selected) if self.remote_source else []
        if self.local_source or self.remote_source:self.preserve_checkbox.grid()
        else:self.preserve_checkbox.grid_remove()
        self.extract_button.configure(state="normal" if names and not self.busy else "disabled",text="本地解压" if self.local_source else "下载所选" if self.remote_source else "本地解压")
        if selected and not self.busy and (self.local_source or self.remote_source):
            action="下载" if self.remote_source else "解压"
            self.status.configure(text=f"已选 {len(selected)} 项 · 可{action} {len(names)} 个文件" if names else f"已选 {len(selected)} 项 · 没有可{action}的文件")
    def copy_path(self):
        selected=self.selected_paths()
        if selected:
            self.clipboard_clear();self.clipboard_append("\n".join(selected))
            self.status.configure(text=f"已复制 {len(selected)} 条路径")
    def set_download_status(self, path, status):
        self.download_status[path] = status
        for item in self.tree_items.get(path, ()):
            self.tree.set(item, "download", status)
    def update_file_progress(self, progress):
        name = progress.name.rsplit("/", 1)[-1]
        if len(name) > 72:
            name = f"{name[:44]}…{name[-24:]}"
        if progress.status == "downloading" and progress.downloaded == 0:
            self.set_download_status(progress.name, "等待数据")
            if self.file_progress.get() == 0:
                self.file_progress_label.configure(text=f"等待数据 · {name}")
            return
        fraction = progress.downloaded / progress.size if progress.size else 0
        if progress.status == "completed":
            fraction = 1
        percent = f"{fraction:.1%}" if 0 < fraction < 0.01 else f"{int(fraction * 100)}%"
        phase = {"downloading": "当前文件", "completed": "已完成", "failed": "失败", "cancelled": "已取消"}[progress.status]
        self.set_download_status(progress.name, percent if progress.status == "downloading" else phase)
        self.file_progress.set(fraction)
        self.file_progress_label.configure(text=f"{phase} · {name} · {human(progress.downloaded)} / {human(progress.size)} · {percent}")
    def extract_selected(self):
        if self.busy or not (self.local_source or self.remote_source):return
        selected=self.selected_paths();remote=bool(self.remote_source)
        names=selected_remote_files(self.rows,selected) if remote else selected_documents(self.rows,selected)
        if not names:return
        source = self.remote_source if remote else self.local_source
        try:
            credentials, ca_file = self.connection_for(source) if remote else (None, None)
        except ValueError as exc:
            self.status.configure(text=str(exc));return
        directory=self.app.native_dialog(filedialog.askdirectory,parent=self.app.root,title="选择下载目录" if remote else "选择保存目录",initialdir=self.last_directory,mustexist=True)
        if not directory:return
        eligible=set(names)
        self.skipped=sum(1 for name in selected if not name.endswith("/") and name not in eligible)
        self.last_directory=directory
        preserve=(self.remote_preserve_structure if remote else self.preserve_structure).get()
        remote_version = self.remote_version
        self.busy=True;self.cancel.clear();self.update_selection()
        self.remote_button.configure(state="disabled");self.local_button.configure(state="disabled")
        self.cancel_button.configure(state="normal",text="取消");self.cancel_button.grid()
        self.progress.set(0);self.progress.grid(row=7,column=0,sticky="ew",padx=26,pady=(0,6 if remote else 12))
        if remote:
            self.download_status = dict.fromkeys(names, "等待下载")
            self.tree.configure(displaycolumns="#all")
            for item, path in self.tree_paths.items():
                self.tree.set(item, "download", self.download_status.get(path, ""))
            self.file_progress.set(0)
            self.file_progress_label.configure(text="等待文件数据…")
            self.current_download.grid(row=8, column=0, sticky="ew", padx=26, pady=(0, 12))
        self.status.configure(text=f"正在{'下载' if remote else '解压'} {len(names)} 个文件…")
        self.app.log.info("Pzb：%s %s 个文件", "下载" if remote else "解压", len(names))
        def progress(*value):
            self.extraction.put(("progress",value))
        def work():
            try:
                if remote:
                    result=download_remote_files(source,names,directory,progress,self.cancel,
                                                 preserve=preserve,credentials=credentials,ca_file=ca_file,
                                                 expected_version=remote_version,
                                                 file_progress=lambda value: self.extraction.put(("file_progress",value)))
                else:
                    result=extract_documents(source,names,directory,progress,self.cancel,preserve=preserve)
                self.extraction.put(("done",result))
            except Exception as exc:
                if self.cancel.is_set():self.extraction.put(("done",([],[])))
                else:self.extraction.put(("error",str(exc)))
        threading.Thread(target=work,name="RemoteZipDownload" if remote else "LocalDocuments").start()
        self.after(100,self.poll_extraction)
    def cancel_extraction(self):
        self.cancel.set();self.cancel_button.configure(state="disabled",text="取消中…")
        self.app.log.info("Pzb：请求取消当前任务")
    def poll_extraction(self):
        if self.closed:return
        while True:
            try:kind,result=self.extraction.get_nowait()
            except queue.Empty:
                self.after(100,self.poll_extraction);return
            if kind=="file_progress":
                self.update_file_progress(result)
                continue
            if kind=="progress":
                if len(result)==4:
                    n,total,done,size=result
                    self.progress.set(done/size if size else n/max(1,total))
                    self.status.configure(text=f"总进度 {n}/{total} · {human(done)} / {human(size)}")
                else:
                    n,total=result;self.progress.set(n/max(1,total));self.status.configure(text=f"解压中 {n}/{total}")
                continue
            self.busy=False;self.progress.grid_remove();self.cancel_button.grid_remove()
            if all(status == "等待下载" for status in self.download_status.values()):
                self.current_download.grid_remove()
            pending_status = "已取消" if self.cancel.is_set() else "未下载"
            for path, status in self.download_status.items():
                if status == "等待下载":
                    self.set_download_status(path, pending_status)
            self.remote_button.configure(state="normal");self.local_button.configure(state="normal");self.update_selection()
            if kind=="done":
                successful,failed=result;prefix="已取消 · " if self.cancel.is_set() else ""
                self.status.configure(text=f"{prefix}已保存 {len(successful)} 项 · 失败 {len(failed)} 项 · 跳过 {self.skipped} 项")
                self.app.log.info("Pzb：%s已保存 %s 项，失败 %s 项，跳过 %s 项",prefix,len(successful),len(failed),self.skipped)
                for name,reason in failed[:10]:
                    self.app.log.warning("Pzb：处理 %s 失败：%s",name,reason)
                if failed:self.app.native_dialog(messagebox.showwarning,"下载结果" if self.remote_source else "解压结果","\n".join(f"{name}: {reason}" for name,reason in failed[:10]),parent=self.app.root)
            else:
                self.app.log.warning("Pzb：%s失败：%s","下载" if self.remote_source else "解压",result)
                self.status.configure(text=("下载失败：" if self.remote_source else "解压失败：")+result[:120])
            return
    def open_local(self):
        path=self.app.native_dialog(filedialog.askopenfilename,parent=self.app.root,filetypes=[("ZIP 压缩包","*.zip"),("所有文件","*")])
        if path:self.start(path,False)
    def connection_for(self, source):
        if self.connection_origin:
            try:
                parsed=urlsplit(source);origin=(parsed.hostname.lower(),parsed.port or 443) if parsed.scheme=="https" and parsed.hostname else None
            except ValueError:origin=None
            if origin!=self.connection_origin:
                raise ValueError("连接设置仅适用于原 HTTPS 主机，请重新设置或清除。")
        return self.credentials, self.ca_file
    def start(self, source, remote):
        if self.busy or not source:return
        try:
            credentials, ca_file = self.connection_for(source) if remote else (None, None)
        except ValueError as exc:
            self.app.log.warning("Pzb：连接设置无效：%s",exc)
            self.status.configure(text=str(exc));return
        self.app.log.info("Pzb：开始解析%s压缩包", "远程" if remote else "本地")
        self.busy=True
        self.local_source=None;self.remote_source=None;self.remote_version=None;self.update_selection()
        self.current_download.grid_remove()
        self.download_status.clear()
        self.tree.configure(displaycolumns=ARCHIVE_COLUMNS)
        self.pending_local=None if remote else source;self.pending_remote=source if remote else None
        self.rows=[];self.path_entry.delete(0,"end");self.render();self.status.configure(text="解析中…")
        self.remote_button.configure(state="disabled");self.local_button.configure(state="disabled")
        def work():
            try:
                result=list_remote_archive(source,credentials,ca_file) if remote else (list_archive(source,False),None)
                self.result.put((True,result))
            except Exception as exc:self.result.put((False,str(exc)))
        threading.Thread(target=work,daemon=True,name="ArchiveReader").start()
        self.after(100,self.poll_result)
    def poll_result(self):
        if self.closed:return
        try:ok,result=self.result.get_nowait()
        except queue.Empty:self.after(100,self.poll_result);return
        self.busy=False
        self.remote_button.configure(state="normal");self.local_button.configure(state="normal")
        if ok:
            self.rows,self.remote_version=result
            self.app.log.info("Pzb：解析完成，读取 %s 条目录记录",len(self.rows))
            self.local_source=self.pending_local;self.remote_source=self.pending_remote
            self.preserve_checkbox.configure(variable=self.remote_preserve_structure if self.remote_source else self.preserve_structure)
            self.render()
        else:
            self.app.log.warning("Pzb：解析失败：%s",result)
            self.status.configure(text="解析失败："+result[:160])
    def schedule_render(self):
        if self.job:self.after_cancel(self.job)
        self.job=self.after(250,self.render)
    def render(self):
        self.job=None
        try:visible=filter_entries(filter_directory(self.rows,self.path_entry.get(),self.recursive.get()),self.term.get(),self.regex.get())
        except re.error:self.status.configure(text="正则表达式无效");return
        self.tree.delete(*self.tree.get_children())
        self.tree_paths.clear()
        self.tree_items.clear()
        for path,size,compressed,directory in visible[:10000]:
            sizes = ("—", "—") if directory else (human(size), human(compressed))
            item=self.tree.insert("","end",values=(path,*sizes,self.download_status.get(path,"")))
            self.tree_paths[item]=path
            self.tree_items.setdefault(path, []).append(item)
        if not self.busy:
            self.status.configure(text=f"匹配 {len(visible):,} / {len(self.rows):,} 项"+(" · 本地 ZIP · 可解压普通文档" if self.local_source else " · 远程 ZIP · 可下载所选文件" if self.remote_source else "")+(" · 仅显示前 10,000 项，请缩小搜索范围" if len(visible)>10000 else ""))
        self.update_selection()
    def shutdown(self):
        self.closed=True;self.cancel.set();self.credentials=None
        if self.job:self.after_cancel(self.job);self.job=None
