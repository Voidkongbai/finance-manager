from pathlib import Path
import json
import sqlite3

import pytest

from finance_manager import db, demo, security
from conftest import sign_in
from test_security import new_client


def project(tmp_path):
    (tmp_path/'pyproject.toml').write_text('[project]\nname="finance-manager"\n')
    return tmp_path


def test_demo_formal_business_permissions_totals_clear_and_rebuild(tmp_path):
    root=project(tmp_path)
    formal=root/'data'/'formal.sqlite3';db.initialize(str(formal));original=formal.read_bytes()
    directory=demo.init(root)
    assert directory.stat().st_mode&0o777==0o700
    assert (directory/'credentials.json').stat().st_mode&0o777==0o600
    with pytest.raises(ValueError):demo.init(root)
    credentials=json.loads((directory/'credentials.json').read_text())
    path=directory/'demo.sqlite3'
    with new_client(path) as c:
        sign_in(c,credentials['username'],credentials['password'])
        books=c.get('/api/ledgers').json();assert len(books)==2
        net=[]
        for book in books:
            owner=c.get('/api/auth/session').json()['user']['id']
            assert book['owner_user_id']==owner
            root_url=f"/api/ledgers/{book['id']}"
            net.append(c.get(root_url+'/balances').json()['net_balance'])
            assert len(c.get(root_url+'/statistics').json()['months'])==3
            assert all(e['actor_user_id']==owner for e in c.get(root_url+'/audit?limit=200').json()['items'])
        assert sorted(net)==['5640.00','64120.00']
        safety=demo.clear(root)
        assert Path(safety).is_file()
        assert c.get('/api/ledgers').status_code==401
        credentials=json.loads((directory/'credentials.json').read_text())
        sign_in(c,credentials['username'],credentials['password'])
        assert c.get('/api/ledgers').json()==[]
        demo.clear(root,rebuild=True)
        credentials=json.loads((directory/'credentials.json').read_text())
        sign_in(c,credentials['username'],credentials['password'])
        assert len(c.get('/api/ledgers').json())==2
    assert formal.read_bytes()==original


def test_demo_rejects_wrong_path_unmarked_or_linked_database(tmp_path):
    with pytest.raises(ValueError):demo.init(tmp_path)
    root=project(tmp_path);directory=root/'.demo';directory.mkdir()
    ordinary=directory/'demo.sqlite3';db.initialize(str(ordinary));before=ordinary.read_bytes()
    with pytest.raises(ValueError):demo.clear(root)
    assert ordinary.read_bytes()==before
    directory.rename(root/'not-demo')
    directory.symlink_to(root/'not-demo',target_is_directory=True)
    with pytest.raises(ValueError):demo.clear(root)
