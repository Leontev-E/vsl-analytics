"""Signed first/final beacon -> private root broker -> validated catalog -> stats.

Synthetic metadata/files and isolated DB/socket only; no external network/KT writes.
"""
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'));sys.path.insert(0,str(ROOT/'tools'))
from server import App
from catalog_broker import UnixBrokerServer
from catalog_sync import CatalogDaemon


@unittest.skipUnless(os.name=='posix','private Unix broker integration requires Linux')
class FirstVisit(unittest.TestCase):
    def test_final_first_beacon_survives_registration_without_client_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=pathlib.Path(tmp);land=base/'lander';folder=land/'clone';folder.mkdir(parents=True)
            (folder/'index.php').write_text('<html><head></head><body>'+(' '*9000)+'<?php @include "/opt/keitaro-vsl/current/include.php"; ?><video></video><form></form></body></html>')
            cfg={'registry':{},'registry_path':str(base/'registry.json'),'db_path':str(base/'events.db'),
                 'token_secret':'aa'*32,'cookie_secret':'bb'*32,'catalog_socket':str(base/'catalog.sock')}
            (base/'config.json').write_text(json.dumps(cfg));(base/'registry.json').write_text('{}')
            (base/'client.json').write_text(json.dumps({'token_secret':cfg['token_secret'],'registry':{}}))
            args=SimpleNamespace(root=str(land),config=str(base/'config.json'),projection=str(base/'client.json'),
                                 registry=str(base/'registry.json'),ledger=str(base/'ledger.json'),interval=60,
                                 credentials=None,offers_file=None)
            offer={'id':10803,'name':'New exact name','state':'active','offer_type':'local',
                   'local_path':'/lander/clone/index.php','action_options':{'folder':'clone'}}
            daemon=CatalogDaemon(args,metadata_fetch=lambda:[offer]);broker=UnixBrokerServer(cfg['catalog_socket'],daemon.broker)
            # Non-root fixture owner avoids requiring a real production service group.
            from unittest.mock import patch
            with patch('catalog_broker.os.geteuid',return_value=1001):broker.start()
            app=App(cfg);thread=None
            try:
                token=app.sign_token({'offer':'clone','sid':'a'*32,'exp':int(time.time())+7200,'test':True})
                result=app.ingest({'token':token,'events':[{'seq':1,'type':'page'},{'seq':2,'type':'play'},
                     {'seq':3,'type':'duration','t':100},{'seq':4,'type':'time','t':10,'delta':10},
                     {'seq':5,'type':'leave','t':10}]})
                self.assertEqual(result['registration'],'pending');self.assertEqual(result['accepted'],5)
                thread=threading.Thread(target=daemon.run,daemon=True);thread.start()
                deadline=time.monotonic()+8
                while 'clone' not in app.registry and time.monotonic()<deadline:
                    app.refresh_registry();time.sleep(.05)
                data=app.stats({'offer':['clone'],'test':['1']})
                self.assertEqual(data['offer']['offer_id'],10803)
                self.assertEqual(data['offer']['offer_name'],'New exact name')
                self.assertEqual(data['metrics']['opens'],1);self.assertEqual(data['metrics']['median_depth_pct'],10)
                self.assertEqual(data['charts']['exits']['sample_size'],1)
                # The same first visitor was never resent to create these results.
                with app.db() as db:self.assertEqual(db.execute('SELECT count(*) FROM events').fetchone()[0],0)
            finally:
                app.close();daemon.close();broker.close()
                if thread:thread.join(timeout=2)
                self.assertFalse(thread and thread.is_alive())

if __name__=='__main__':unittest.main()
