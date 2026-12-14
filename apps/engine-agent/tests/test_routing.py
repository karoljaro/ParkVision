import copy
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from parkvision_agent.routing import calculate
from parkvision_agent import integration_pb2 as p
from parkvision_agent.files import SafetyError


def fixture():
    now=datetime.now(timezone.utc)
    spatial=dict(schema_version=1,kind='parkvision_spatial_map',id='m',revision=1,
        parkings=[dict(id='A',name='Synthetic A')],frames=[dict(id='f',kind='metric',units='metre',axes='x_right_y_up',reference='synthetic calibrated frame')],
        areas=[dict(id='a',parking_id='A',frame_id='f',name='Ground',level='0')],slots=[dict(parking_id='A',id='s',label=None)],cameras=[],
        features=[dict(id='slot',area_id='a',kind='slot',shape='Polygon',coordinates=[[9,-1],[11,-1],[11,1],[9,1]],slot_id='s',orientation_deg=0,provenance=dict(status='operator_approved',method='synthetic',source='unit',confidence=None,approval_ref='unit only',extrapolated=False))])
    graph=dict(schema_version=1,map_id='m',map_revision=1,weight_units='metre',nodes=[dict(id='entry',area_id='a',point=[0,0],kind='entrance',slot_id=None),dict(id='s-access',area_id='a',point=[9,0],kind='slot_access',slot_id='s')],edges=[dict(id='e',**{'from':'entry','to':'s-access'},cost=9,status='operator_approved',source='synthetic')])
    import json
    q=p.RoutingQuery(map=p.Pin(id='m',revision=1,sha256=b'a'*32),configuration_revision=1,settings_sha256=b'b'*32,graph_utf8=json.dumps(graph).encode(),start_node='entry',as_of_utc=now.isoformat())
    q.candidates.add(slot_id='s',valid_until_utc=(now+timedelta(seconds=30)).isoformat(),trust_mode='qualified')
    return SimpleNamespace(spatial=spatial,map_hash=b'a'*32),q,now,graph


class RoutingTests(unittest.TestCase):
    def test_actual_engine_algorithm_and_no_ml(self):
        unit,q,now,_=fixture();r=calculate(unit,q,'A',now=now)
        assert r.status=='route' and r.slot_id=='s' and list(r.nodes)==['entry','s-access'] and r.cost==9
        assert 'torch' not in sys.modules and 'torchvision' not in sys.modules


    def test_closures_expiry_and_demonstration(self):
        unit,q,now,_=fixture();q.closed_edges.append('e')
        assert calculate(unit,q,'A',now=now).status=='no_route'
        q.ClearField('closed_edges');q.candidates[0].valid_until_utc=now.isoformat()
        assert calculate(unit,q,'A',now=now).status=='no_available_slot'
        q.candidates[0].valid_until_utc=(now+timedelta(seconds=5)).isoformat();q.candidates[0].trust_mode='demonstration'
        assert calculate(unit,q,'A',now=now).trust_mode=='demonstration'


    def test_pin_scope_calibration_and_unapproved_edges(self):
        import json
        unit,q,now,graph=fixture();q.map.revision=2
        with self.assertRaises(SafetyError):calculate(unit,q,'A',now=now)
        q.map.revision=1
        with self.assertRaises(SafetyError):calculate(unit,q,'B',now=now)
        graph['edges'][0]['status']='inferred';q.graph_utf8=json.dumps(graph).encode()
        assert calculate(unit,q,'A',now=now).status=='no_route'
        unit.spatial['frames'][0].update(kind='image',units='pixel',axes='x_right_y_down')
        assert calculate(unit,q,'A',now=now).status=='missing_calibration'


    def test_cross_frames_require_explicit_edges_and_cost(self):
        import json
        unit,q,now,g=fixture()
        unit.spatial['frames'].append(dict(id='f2',kind='metric',units='metre',axes='x_right_y_up',reference='independent floor'))
        unit.spatial['areas'].append(dict(id='b',parking_id='A',frame_id='f2',name='Upper',level='1'))
        unit.spatial['features'][0]['area_id']='b';g['nodes'][1]['area_id']='b'
        g['edges']=[];q.graph_utf8=json.dumps(g).encode()
        assert calculate(unit,q,'A',now=now).status=='no_route'
        g['edges']=[dict(id='ramp',**{'from':'entry','to':'s-access'},cost=42,status='operator_approved',source='explicit synthetic ramp')];q.graph_utf8=json.dumps(g).encode()
        assert calculate(unit,q,'A',now=now).cost==42

    def test_schematic_guidance_uses_directed_cost_and_exact_access(self):
        import json
        unit,q,now,g=fixture()
        unit.spatial['frames'][0].update(kind='image',units='pixel',axes='x_right_y_down')
        g['weight_units']='relative'
        for slot,cost in [('far',3),('isolated',None)]:
            unit.spatial['slots'].append(dict(parking_id='A',id=slot,label=None))
            g['nodes'].append(dict(id=slot,area_id='a',point=[100 if cost else 1,0],kind='slot_access',slot_id=slot))
            q.candidates.add(slot_id=slot,valid_until_utc=(now+timedelta(seconds=5)).isoformat(),trust_mode='qualified')
            if cost:
                g['edges'].append(dict(id='cheap',**{'from':'entry','to':slot},cost=cost,status='operator_approved',source='test'))
        q.graph_utf8=json.dumps(g).encode()
        assert calculate(unit,q,'A',now=now).status=='missing_calibration'
        q.local_guidance=True
        assert calculate(unit,q,'A',now=now).slot_id=='far'
        q.closed_edges.append('cheap')
        assert calculate(unit,q,'A',now=now).slot_id=='s'
        q.closed_edges.append('e')
        assert calculate(unit,q,'A',now=now).status=='no_route'
