"""Single-owner background runtime: RPC, task state, persistence, and logging."""
import copy, logging, logging.handlers, queue, time, threading, re, traceback, os, sys
from pathlib import Path
from engine import Engine, find_engine, load_state, save_state
from tasks import Controller, new_task, target, prepare_batch
MAX_LOG_BYTES=2*1024*1024
def redact(value):
    return re.sub(r'https?://[^\s"\']+',lambda m:m.group(0).split("?")[0].split("#")[0] if "@" not in m.group(0) else "[URL]",str(value))
class LogService:
    def __init__(self,store,filename="app.log"):
        self.directory=Path(store)/"logs";self.startup_error=None;self.listener=None
        self.logger=logging.Logger("nexora",logging.INFO)
        self.logger.addHandler(logging.NullHandler())
        try:
            self.directory.mkdir(parents=True,exist_ok=True)
            self.handler=logging.handlers.RotatingFileHandler(self.directory/filename,maxBytes=MAX_LOG_BYTES,backupCount=3,encoding="utf-8")
        except OSError as exc:
            self.startup_error=exc
            return
        self.queue=queue.Queue()
        self.handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s [%(threadName)s] %(message)s",datefmt="%Y-%m-%d %H:%M:%S"))
        self.qhandler=logging.handlers.QueueHandler(self.queue)
        self.logger.addHandler(self.qhandler);self.listener=logging.handlers.QueueListener(self.queue,self.handler);self.listener.start()
    def info(self,message,*args):self.logger.info(redact(message % args if args else message))
    def warning(self,message,*args):self.logger.warning(redact(message % args if args else message))
    def error(self,message,*args):self.logger.error(redact(message % args if args else message))
    def close(self):
        if self.listener is not None:
            self.logger.removeHandler(self.qhandler)
            self.listener.stop()
            self.handler.close()
            self.listener=None
def tail(path,max_bytes=128*1024,max_lines=900):
    try:
        with Path(path).open("rb") as f:
            f.seek(0,2);size=f.tell();f.seek(max(0,size-max_bytes));data=f.read(max_bytes)
        text=data.decode("utf-8",errors="replace")
        if size>max_bytes:text=text.split("\n",1)[-1]
        return "\n".join(text.splitlines()[-max_lines:])
    except FileNotFoundError:return "暂无日志。"
    except OSError as e:return f"读取日志失败：{e}"
class InstanceLock:
    """Prevent a newly-launched app from racing an old instance's final state save."""
    def __init__(self,path):self.path=Path(path);self.file=None
    def acquire(self):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        f=self.path.open("a+b")
        try:
            if sys.platform=="win32":
                import msvcrt
                if f.seek(0,2)==0:f.write(b"\0");f.flush()
                f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            f.close();return False
        self.file=f;return True
    def release(self):
        if self.file:
            self.file.close();self.file=None

class Runtime:
    """All mutations run on one worker. UI gets detached snapshots, never RPC calls."""
    def __init__(self,store,engine_factory=Engine,engine_lookup=find_engine,interval=0.6,*,log=None):
        self.store=Path(store);self.statefile=self.store/"tasks.json"
        self.log=LogService(self.store) if log is None else log;self.owns_log=log is None
        self.commands=queue.Queue();self.events=queue.Queue();self.snapshots=queue.Queue(maxsize=1)
        self.engine_factory=engine_factory;self.engine_lookup=engine_lookup;self.interval=interval
        self.thread=threading.Thread(target=self.run,name="DownloadWorker",daemon=True);self.lock=InstanceLock(self.store/"instance.lock")
        self.stopped=threading.Event();self.closing=False;self.engine=None;self.ready=False;self.version="";self.failed=0;self.engine_at=0;self.retry_at=0
        self.controller=Controller();self.directory=str(Path.home()/"Downloads");self.threads=16
        self.last_save=0;self.dirty=False;self.last_snapshot=None;self.state_signature=None
    def start(self):self.thread.start()
    def send(self,kind,*args):
        if not self.closing:self.commands.put((kind,args))
    def stop(self):
        if not self.closing:self.closing=True;self.commands.put(("shutdown",()))
    def emit(self,kind,*args):self.events.put((kind,args))
    def publish(self):
        snap={"tasks":copy.deepcopy(self.controller.tasks),"directory":self.directory,"threads":self.threads,"ready":self.ready,"version":self.version}
        try:self.snapshots.put_nowait(snap)
        except queue.Full:
            try:self.snapshots.get_nowait()
            except queue.Empty:pass
            try:self.snapshots.put_nowait(snap)
            except queue.Full:pass
    def persist(self,force=False):
        if not self.dirty and not force:return
        now=time.monotonic()
        if not force and now-self.last_save<3:return
        try:
            save_state(self.statefile,dict(tasks=self.controller.tasks,directory=self.directory,threads=self.threads))
            self.last_save=now;self.dirty=False
        except Exception as e:self.log.error("任务记录写入失败: %s",e);self.emit("notice","保存记录失败："+str(e))
    def event_changes(self,previous):
        for t in self.controller.tasks:
            before=previous.get(t["id"]);after=(t["status"],t.get("intent"),t.get("error",""))
            if before!=after:
                self.log.info("任务 %s [%s] 状态 %s，进度 %s/%s 字节%s",t["id"][:8],t["name"],t["status"],t.get("done",0),t.get("total",0),("，原因："+t["error"]) if t.get("error") else "")
        self.dirty=True
    def states(self):return {t["id"]:(t["status"],t.get("intent"),t.get("error","")) for t in self.controller.tasks}
    def task(self,id):
        return next((t for t in self.controller.tasks if t["id"]==id),None)
    def handle(self,kind,args):
        if kind=="add":
            request,url,directory,name,threads,confirmed=args
            try:
                t=new_task(url,directory,name,threads)
                if Path(str(target(t))+".aria2").exists() and not confirmed:
                    self.emit("confirm",request,url,directory,name,threads);return
                previous=self.states();self.controller.add(t);self.directory=t["directory"];self.threads=t["threads"];self.event_changes(previous);self.persist(True);self.emit("added",request)
            except Exception as e:self.log.warning("添加任务失败: %s",e);self.emit("error",request,str(e))
            return
        if kind=="batch_add":
            request,raw,directory,threads=args
            try:
                plan=prepare_batch(raw,directory,threads,self.controller.tasks)
                before=self.states();added=0
                for t in plan["tasks"]:
                    try:
                        # No immediate RPC per item: the normal bounded polling queue launches tasks.
                        if os.path.lexists(target(t)) or os.path.lexists(str(target(t))+".aria2"):
                            raise ValueError("目标文件或断点在添加时已出现，未覆盖："+t["name"])
                        self.controller.add(t,launch=False);added+=1
                        self.directory=t["directory"];self.threads=t["threads"]
                    except (ValueError,OSError) as e:plan["errors"].append(str(e))
                if added:self.event_changes(before);self.persist(True)
                summary={k:plan[k] for k in ("duplicates","invalid","existing","renamed","errors")};summary["added"]=added
                self.log.info("批量添加：%s",summary);self.emit("batch_added",request,summary)
            except Exception as e:
                self.log.warning("批量添加失败：%s",e);self.emit("error",request,str(e))
            return
        if kind in ("toggle","remove"):
            id=args[0];t=self.task(id)
            try:
                if not t:raise ValueError("任务已不存在")
                before=self.states()
                if kind=="toggle":
                    if t.get("intent")=="run" and t["status"]!="paused":self.controller.pause(t)
                    else:self.controller.resume(t)
                else:
                    deletion=bool(args[1]) if len(args)>1 else False
                    result=self.controller.remove(t,deletion)
                    self.log.info("移除任务 %s；清理缓存：%s；保留已完成文件：%s",id[:8],", ".join(result["cache_removed"]) or "无",result["completed_preserved"])
                    self.emit("notice","任务已移除，已删除下载缓存" if result["cache_removed"] else "任务已移除，文件已保留" if not deletion or result["completed_preserved"] else "任务已移除，无剩余缓存")
                self.event_changes(before);self.persist(True);self.emit("done",id)
            except Exception as e:
                self.log.error("%s 操作失败: %s",kind,e);self.dirty=True;self.persist(True);self.emit("error",id,str(e))
    def start_engine(self):
        self.log.info("启动内置 aria2")
        exe=self.engine_lookup()
        if not exe:raise RuntimeError("没有找到内置 aria2")
        self.engine=self.engine_factory(exe,self.log.directory);self.engine_at=time.monotonic();self.ready=False;self.emit("notice","内核启动中")
    def stop_engine(self):
        if self.engine:
            try:
                result=self.engine.close()
                if result:self.log.info("aria2 关闭结果：%s",result)
            except Exception as e:self.log.warning("内核关闭异常: %s",e)
        self.engine=None;self.ready=False;self.controller.detach()
    def tick(self):
        now=time.monotonic()
        if not self.engine:
            if now>=self.retry_at:
                try:self.start_engine()
                except Exception as e:self.log.error("内核启动失败: %s",e);self.emit("notice",str(e));self.retry_at=now+5
            return
        if not self.ready:
            try:
                if self.engine.ready():
                    self.version=self.engine.call("getVersion")["version"];self.ready=True;self.failed=0;self.controller.attach(self.engine);self.log.info("aria2 %s 已连接",self.version);self.emit("notice","内核已连接 · 自动恢复未完成任务")
                elif now-self.engine_at>10:raise RuntimeError("内核连接超时")
            except Exception as e:
                self.log.error("内核连接失败: %s",e);self.stop_engine();self.retry_at=now+3;self.emit("notice","内核重新连接中")
            return
        previous=self.states();before=[(t.get("done"),t.get("status"),t.get("gid")) for t in self.controller.tasks]
        try:self.controller.poll(16,should_stop=lambda:self.closing);self.failed=0
        except Exception as e:
            self.failed+=1;self.log.warning("RPC 轮询失败 (%s): %s",self.failed,e)
        if self.engine.proc.poll() is not None or self.failed>=3:
            self.log.warning("内核失去响应，后台恢复")
            self.stop_engine();self.retry_at=now+2;self.emit("notice","内核重新连接中…")
            self.failed=0;self.dirty=True
        if previous!=self.states():self.event_changes(previous)
        if before!=[(t.get("done"),t.get("status"),t.get("gid")) for t in self.controller.tasks]:self.dirty=True
        self.persist()
    def run(self):
        try:
            acquired=self.lock.acquire()
        except OSError as e:
            self.log.error("实例锁启动失败：%s",e);self.emit("instance_busy","无法创建实例锁，请检查应用数据目录权限。");self.closing=True
            if self.owns_log:self.log.close()
            self.stopped.set();return
        if not acquired:
            self.log.warning("已有 Nexora 实例在运行或退出，跳过 Aria2 内核启动")
            self.emit("instance_busy","另一个 Nexora 实例仍在运行或正在安全退出，请稍后重新打开。")
            self.closing=True
            if self.owns_log:self.log.close()
            self.stopped.set();return
        try:
            self.log.info("Aria2 后台服务启动")
            state=load_state(self.statefile);self.controller=Controller(state.get("tasks",[]));self.directory=state.get("directory",self.directory);self.threads=state.get("threads",16)
            self.log.info("已读取 %s 个历史任务",len(self.controller.tasks));self.publish()
            next_tick=0
            while True:
                try:k,a=self.commands.get(timeout=max(0,min(.25,next_tick-time.monotonic())))
                except queue.Empty:k=None;a=()
                if k=="shutdown":break
                if k:self.handle(k,a);self.publish()
                if not self.closing and time.monotonic()>=next_tick:
                    self.tick();self.publish();next_tick=time.monotonic()+self.interval
        except Exception as e:
            self.log.error("后台异常: %s",traceback.format_exc());self.emit("notice","后台异常："+str(e))
        finally:
            started=time.monotonic()
            try:
                self.log.info("正在保存任务并关闭内核");self.persist(True);self.stop_engine();self.persist(True)
                self.log.info("后台服务已安全停止，退出用时 %.3f 秒",time.monotonic()-started)
            finally:
                if self.owns_log:self.log.close()
                self.lock.release();self.stopped.set()
