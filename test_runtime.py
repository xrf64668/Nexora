import threading,time,tempfile,unittest
from pathlib import Path
from runtime import Runtime,tail,redact,InstanceLock
from engine import load_state
class DummyProcess:
    def poll(self):return None
class EngineStub:
    def __init__(self,exe,folder):
        self.proc=DummyProcess();self.block=threading.Event();self.entered=threading.Event();self.pause=False;self.n=0
    def ready(self):return True
    def add(self,t):self.n+=1;return str(self.n)
    def call(self,method,*args):
        if method=="getVersion":return {"version":"1.37.0"}
        if method=="forcePause":self.pause=True
        if method=="unpause":self.pause=False
        return "ok"
    def status(self,gid):
        self.entered.set();self.block.wait(.5)
        return {"status":"paused" if self.pause else "active","totalLength":"100","completedLength":"30","downloadSpeed":"1","connections":"1"}
    def close(self):self.block.set()
class RuntimeTests(unittest.TestCase):
    def wait(self,pred,timeout=5):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if pred():return
            time.sleep(.02)
        self.fail("timeout waiting for runtime")
    def test_worker_slow_rpc_does_not_block_commands(self):
        with tempfile.TemporaryDirectory() as d:
            rt=Runtime(d,engine_factory=EngineStub,engine_lookup=lambda:"fake",interval=.05);rt.start()
            try:
                self.wait(lambda:rt.ready)
                rt.send("add","req","https://example.org/test?token=secret",d,"test.bin","16",False)
                self.wait(lambda:bool(rt.controller.tasks));id=rt.controller.tasks[0]["id"]
                self.wait(lambda:rt.engine.entered.is_set())
                start=time.monotonic();rt.send("toggle",id);self.assertLess(time.monotonic()-start,.05)
                rt.engine.block.set()
                self.wait(lambda:not rt.events.empty() and rt.events.get_nowait()==("done",(id,)))
                self.assertEqual(rt.controller.tasks[0]["status"],"paused")
                self.assertEqual(load_state(Path(d)/"tasks.json")["tasks"][0]["intent"],"pause")
            finally:
                rt.stop();self.assertTrue(rt.stopped.wait(5))
            log=tail(Path(d)/"logs/app.log")
            self.assertIn("状态 paused",log);self.assertIn("后台服务已安全停止",log);self.assertNotIn("token=secret",log)
    def test_batch_persists_all_tasks_before_rpc(self):
        with tempfile.TemporaryDirectory() as d:
            rt=Runtime(d,engine_factory=EngineStub,engine_lookup=lambda:"fake")
            try:
                rt.handle("batch_add",("request","https://example.org/a.iso\nhttps://example.org/b.iso\nhttps://example.org/a.iso",d,"16"))
                stored=load_state(Path(d)/"tasks.json")
                self.assertEqual(len(stored["tasks"]),2)
                self.assertTrue(all(t["gid"] is None for t in stored["tasks"]))
                kind,args=rt.events.get_nowait();self.assertEqual(kind,"batch_added")
                self.assertEqual((args[1]["added"],args[1]["duplicates"]),(2,1))
            finally:rt.log.close()
    def test_instance_lock_prevents_second_runtime(self):
        with tempfile.TemporaryDirectory() as d:
            first=InstanceLock(Path(d)/"instance.lock");second=InstanceLock(Path(d)/"instance.lock")
            self.assertTrue(first.acquire())
            try:self.assertFalse(second.acquire())
            finally:first.release()
            self.assertTrue(second.acquire());second.release()
    def test_busy_runtime_does_not_overwrite_existing_state(self):
        with tempfile.TemporaryDirectory() as d:
            from engine import save_state
            original={"tasks":[{"name":"preserve"}]}
            save_state(Path(d)/"tasks.json",original)
            lock=InstanceLock(Path(d)/"instance.lock");self.assertTrue(lock.acquire())
            rt=Runtime(d,engine_factory=EngineStub,engine_lookup=lambda:"fake")
            try:
                rt.start();self.assertTrue(rt.stopped.wait(3))
                kind,_=rt.events.get_nowait();self.assertEqual(kind,"instance_busy")
                self.assertEqual(load_state(Path(d)/"tasks.json"),original)
            finally:lock.release()
    def test_tail_and_redaction(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"test.log";p.write_text("line1\nline2\nline3",encoding="utf-8")
            self.assertEqual(tail(p,max_lines=2),"line2\nline3")
            self.assertEqual(redact("https://example.org/a?secret=abc"),"https://example.org/a")
    def test_queue_snapshot_detached(self):
        with tempfile.TemporaryDirectory() as d:
            rt=Runtime(d,engine_factory=EngineStub,engine_lookup=lambda:"fake")
            rt.controller.tasks=[{"id":"x","status":"waiting"}];rt.publish()
            snap=rt.snapshots.get_nowait();snap["tasks"][0]["status"]="removed"
            self.assertEqual(rt.controller.tasks[0]["status"],"waiting");rt.log.close()
if __name__=="__main__":unittest.main()
