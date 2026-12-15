import asyncio,importlib,sqlite3,tempfile,unittest,inspect
from pathlib import Path
from unittest.mock import patch
api=importlib.import_module('fastapi_app.api.v1.analytics.router')
from myUtils import analytics_db as db
class MainPortTests(unittest.IsolatedAsyncioTestCase):
 async def test_workspace_path_resolves_at_call_time(self):
  with tempfile.TemporaryDirectory() as tmp:
   a=Path(tmp)/'a.db';b=Path(tmp)/'b.db'
   with patch.object(api.settings,'DATABASE_PATH',str(a)):self.assertEqual(api._analytics_db_path(),a)
   with patch.object(api.settings,'DATABASE_PATH',str(b)):self.assertEqual(api._analytics_db_path(),b)
   self.assertTrue(a.exists() and b.exists())
 async def test_overlapping_collections_pin_independent_workspaces(self):
  with tempfile.TemporaryDirectory() as tmp:
   a=Path(tmp)/'a.db';b=Path(tmp)/'b.db';started=asyncio.Event();resume=asyncio.Event()
   @api._workspace_collection
   async def work():
    before=api._analytics_db_path();started.set();await resume.wait()
    await api._save_records_async('douyin',[{'video_id':'A','account_id':'A'}])
    return before,api._analytics_db_path()
   with patch.object(api.settings,'DATABASE_PATH',str(a)):
    task=asyncio.create_task(work());await started.wait()
    with patch.object(api.settings,'DATABASE_PATH',str(b)):
     api._save_records('douyin',[{'video_id':'B','account_id':'B'}]);resume.set();result=await task
     self.assertEqual(api._analytics_db_path(),b)
    self.assertEqual(result,(a,a))
   for path,video in [(a,'A'),(b,'B')]:
    with sqlite3.connect(path) as c:self.assertEqual(c.execute('SELECT video_id FROM video_analytics').fetchall(),[(video,)])
 async def test_duration_missing_metrics_and_zero_survive(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'fixture.db';db.ensure_analytics_schema(path)
   for data in [{'account_id':'A','duration':17,'play_count':9,'like_count':8},{'account_id':'A','like_count':0}]:
    db.upsert_video_analytics_by_key(path,platform='douyin',video_id='x',data=data)
   with sqlite3.connect(path) as c:self.assertEqual(c.execute('SELECT duration,play_count,like_count FROM video_analytics').fetchone(),(17,9,0))
 def test_current_main_pagination_not_reverted(self):
  self.assertIn('offset',inspect.signature(api.get_analytics).parameters)
  self.assertIn('videos_only',inspect.signature(api.get_analytics).parameters)
 def test_import_time_db_binding_removed(self):self.assertFalse(hasattr(api,'DB_PATH'))
