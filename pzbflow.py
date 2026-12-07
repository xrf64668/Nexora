"""PzbFlow desktop page."""
import queue, threading, re
from tkinter import filedialog, ttk, messagebox
from pathlib import Path
import customtkinter as ctk
from archive_reader import list_archive, filter_entries
from local_documents import extract_documents, document_name

class ArchivePage(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent", corner_radius=0)
        self.app=app; self.rows=[]; self.result=queue.Queue(); self.busy=False; self.closed=False; self.job=None; self.local_source=None; self.last_directory=str(Path.home()/"Downloads"); self.cancel=threading.Event(); self.extraction=queue.Queue()
        self.grid_columnconfigure(0,weight=1); self.grid_rowconfigure(4,weight=1)
        ctk.CTkLabel(self,text="PzbFlow",font=ctk.CTkFont(size=28,weight="bold")).grid(row=0,column=0,sticky="w",padx=26,pady=(26,4))
        ctk.CTkLabel(self,text="远程与本地 ZIP 文件目录浏览",text_color="gray").grid(row=1,column=0,sticky="w",padx=26,pady=(0,17))
        source=ctk.CTkFrame(self,fg_color="transparent")
        source.grid(row=2,column=0,sticky="ew",padx=26,pady=4);source.grid_columnconfigure(0,weight=1)
        self.url=ctk.CTkEntry(source,placeholder_text="输入 HTTP(S) ZIP 地址")
        self.url.grid(row=0,column=0,sticky="ew",padx=(0,8))
        self.remote_button=ctk.CTkButton(source,text="解析",width=74,command=lambda:self.start(self.url.get().strip(),True))
        self.remote_button.grid(row=0,column=1,padx=4)
        self.local_button=ctk.CTkButton(source,text="本地 ZIP",width=90,command=self.open_local)
        self.local_button.grid(row=0,column=2)
        search=ctk.CTkFrame(self,fg_color="transparent")
        search.grid(row=3,column=0,sticky="ew",padx=26,pady=(12,8));search.grid_columnconfigure(0,weight=1)
        self.term=ctk.CTkEntry(search,placeholder_text="搜索文件名称或完整路径")
        self.term.grid(row=0,column=0,sticky="ew");self.term.bind("<KeyRelease>",lambda _:self.schedule_render())
        self.regex=ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(search,text="正则",variable=self.regex,command=self.schedule_render,width=72).grid(row=0,column=1,padx=(12,0))
        frame=ctk.CTkFrame(self,fg_color="transparent")
        frame.grid(row=4,column=0,sticky="nsew",padx=26,pady=4)
        frame.grid_columnconfigure(0,weight=1);frame.grid_rowconfigure(0,weight=1)
        self.tree=ttk.Treeview(frame,columns=("path","size","compressed"),show="headings",selectmode="extended")
        for k,t,w in (("path","文件路径",390),("size","原始字节",100),("compressed","压缩字节",100)):
            self.tree.heading(k,text=t);self.tree.column(k,width=w,minwidth=70,stretch=k=="path")
        self.tree.grid(row=0,column=0,sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>",lambda _:self.update_selection())
        self.tree.bind("<Command-a>",self.select_all)
        self.tree.bind("<Control-a>",self.select_all)
        scrollbar=ttk.Scrollbar(frame,orient="vertical",command=self.tree.yview)
        scrollbar.grid(row=0,column=1,sticky="ns");self.tree.configure(yscrollcommand=scrollbar.set)
        hbar=ttk.Scrollbar(frame,orient="horizontal",command=self.tree.xview)
        hbar.grid(row=1,column=0,sticky="ew");self.tree.configure(xscrollcommand=hbar.set)
        bottom=ctk.CTkFrame(self,fg_color="transparent")
        bottom.grid(row=5,column=0,sticky="ew",padx=26,pady=(8,16));bottom.grid_columnconfigure(0,weight=1)
        self.status=ctk.CTkLabel(bottom,text="等待解析",anchor="w",text_color="gray")
        self.status.grid(row=0,column=0,sticky="ew")
        ctk.CTkButton(bottom,text="全选",width=65,command=self.select_all).grid(row=0,column=1,padx=4)
        ctk.CTkButton(bottom,text="复制路径",width=90,command=self.copy_path).grid(row=0,column=2,padx=4)
        self.extract_button=ctk.CTkButton(bottom,text="解压所选",width=106,command=self.extract_selected,state="disabled")
        self.extract_button.grid(row=0,column=3,padx=(4,0))
        self.progress=ctk.CTkProgressBar(self);self.progress.set(0)
    def select_all(self,event=None):
        self.tree.selection_set(*self.tree.get_children())
        self.update_selection()
        return "break"
    def selected_paths(self):
        return [self.tree.item(x,"values")[0] for x in self.tree.selection()]
    def update_selection(self):
        eligible=self.local_source and not self.busy and any(document_name(n) for n in self.selected_paths())
        self.extract_button.configure(state="normal" if eligible else "disabled")
    def copy_path(self):
        selected=self.selected_paths()
        if selected:
            self.clipboard_clear();self.clipboard_append("\n".join(selected))
            self.status.configure(text=f"已复制 {len(selected)} 条路径")
    def extract_selected(self):
        if not self.local_source or self.busy:return
        selected=self.selected_paths();names=[name for name in selected if document_name(name)]
        self.skipped=len(selected)-len(names)
        if not names:return
        directory=self.app.native_dialog(filedialog.askdirectory,parent=self.app.root,title="选择保存目录",initialdir=self.last_directory,mustexist=True)
        if not directory:return
        self.last_directory=directory;source=self.local_source
        self.busy=True;self.cancel.clear();self.update_selection()
        self.remote_button.configure(state="disabled");self.local_button.configure(state="disabled")
        self.progress.set(0);self.progress.grid(row=6,column=0,sticky="ew",padx=26,pady=(0,12))
        self.status.configure(text=f"正在解压 {len(names)} 个文件…")
        def work():
            try:
                result=extract_documents(source,names,directory,lambda n,t:self.extraction.put(("progress",(n,t))),self.cancel)
                self.extraction.put(("done",result))
            except Exception as exc:self.extraction.put(("error",str(exc)))
        threading.Thread(target=work,name="LocalDocuments").start()
        self.after(100,self.poll_extraction)
    def poll_extraction(self):
        if self.closed:return
        while True:
            try:kind,result=self.extraction.get_nowait()
            except queue.Empty:
                self.after(100,self.poll_extraction);return
            if kind=="progress":
                n,total=result;self.progress.set(n/max(1,total));self.status.configure(text=f"解压中 {n}/{total}")
                continue
            self.busy=False;self.progress.grid_remove()
            self.remote_button.configure(state="normal");self.local_button.configure(state="normal");self.update_selection()
            if kind=="done":
                successful,failed=result;self.status.configure(text=f"已保存 {len(successful)} 项 · 失败 {len(failed)} 项 · 跳过 {self.skipped} 项")
                if failed:self.app.native_dialog(messagebox.showwarning,"解压结果","\n".join(f"{name}: {reason}" for name,reason in failed[:10]),parent=self.app.root)
            else:self.status.configure(text="解压失败："+result[:120])
            return
    def open_local(self):
        path=self.app.native_dialog(filedialog.askopenfilename,parent=self.app.root,filetypes=[("ZIP 压缩包","*.zip"),("所有文件","*")])
        if path:self.start(path,False)
    def start(self, source, remote):
        if self.busy or not source:return
        self.busy=True
        self.local_source=None;self.update_selection();self.pending_local=None if remote else source
        self.rows=[];self.render();self.status.configure(text="解析中…")
        self.remote_button.configure(state="disabled");self.local_button.configure(state="disabled")
        def work():
            try:self.result.put((True,list_archive(source,remote)))
            except Exception as exc:self.result.put((False,str(exc)))
        threading.Thread(target=work,daemon=True,name="ArchiveReader").start()
        self.after(100,self.poll_result)
    def poll_result(self):
        if self.closed:return
        try:ok,result=self.result.get_nowait()
        except queue.Empty:self.after(100,self.poll_result);return
        self.busy=False
        self.remote_button.configure(state="normal");self.local_button.configure(state="normal")
        if ok:self.rows=result;self.local_source=self.pending_local;self.render()
        else:self.status.configure(text="解析失败："+result[:160])
    def schedule_render(self):
        if self.job:self.after_cancel(self.job)
        self.job=self.after(250,self.render)
    def render(self):
        self.job=None
        try:visible=filter_entries(self.rows,self.term.get(),self.regex.get())
        except re.error:self.status.configure(text="正则表达式无效");return
        self.tree.delete(*self.tree.get_children())
        for path,size,compressed,directory in visible[:10000]:
            self.tree.insert("","end",values=(path,"—" if directory else size,"—" if directory else compressed))
        self.status.configure(text=f"匹配 {len(visible):,} / {len(self.rows):,} 项"+(" · 本地 ZIP" if self.local_source else " · 远程只读" if self.rows else "")+(" · 仅显示前 10,000 项，请缩小搜索范围" if len(visible)>10000 else ""))
        self.update_selection()
    def shutdown(self):
        self.closed=True;self.cancel.set()
        if self.job:self.after_cancel(self.job);self.job=None
