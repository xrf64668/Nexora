"""PzbFlow desktop page."""
import queue, threading, re
from tkinter import filedialog, ttk
import customtkinter as ctk
from archive_reader import list_archive, filter_entries

class ArchivePage(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent", corner_radius=0)
        self.app=app; self.rows=[]; self.result=queue.Queue(); self.busy=False; self.closed=False; self.job=None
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
        self.tree=ttk.Treeview(frame,columns=("path","size","compressed"),show="headings",selectmode="browse")
        for k,t,w in (("path","文件路径",390),("size","原始字节",100),("compressed","压缩字节",100)):
            self.tree.heading(k,text=t);self.tree.column(k,width=w,minwidth=70,stretch=k=="path")
        self.tree.grid(row=0,column=0,sticky="nsew")
        scrollbar=ttk.Scrollbar(frame,orient="vertical",command=self.tree.yview)
        scrollbar.grid(row=0,column=1,sticky="ns");self.tree.configure(yscrollcommand=scrollbar.set)
        hbar=ttk.Scrollbar(frame,orient="horizontal",command=self.tree.xview)
        hbar.grid(row=1,column=0,sticky="ew");self.tree.configure(xscrollcommand=hbar.set)
        bottom=ctk.CTkFrame(self,fg_color="transparent")
        bottom.grid(row=5,column=0,sticky="ew",padx=26,pady=(8,16));bottom.grid_columnconfigure(0,weight=1)
        self.status=ctk.CTkLabel(bottom,text="等待解析",anchor="w",text_color="gray")
        self.status.grid(row=0,column=0,sticky="ew")
        ctk.CTkButton(bottom,text="复制路径",width=90,command=self.copy_path).grid(row=0,column=1)
    def copy_path(self):
        selected=self.tree.selection()
        if selected:
            self.clipboard_clear();self.clipboard_append(self.tree.item(selected[0],"values")[0])
    def open_local(self):
        path=self.app.native_dialog(filedialog.askopenfilename,parent=self.app.root,filetypes=[("ZIP 压缩包","*.zip"),("所有文件","*")])
        if path:self.start(path,False)
    def start(self, source, remote):
        if self.busy or not source:return
        self.busy=True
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
        if ok:self.rows=result;self.render()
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
        self.status.configure(text=f"匹配 {len(visible):,} / {len(self.rows):,} 项"+(" · 仅显示前 10,000 项，请缩小搜索范围" if len(visible)>10000 else ""))
    def shutdown(self):
        self.closed=True
        if self.job:self.after_cancel(self.job);self.job=None
