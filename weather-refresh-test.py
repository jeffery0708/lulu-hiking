from pathlib import Path
import importlib.util,copy,datetime as dt,gzip,json,unittest,urllib.error
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('wr',Path(__file__).with_name('weather-refresh.py'))
w=importlib.util.module_from_spec(spec);spec.loader.exec_module(w)
class WeatherQA(unittest.TestCase):
 def setUp(self):
  self.points={'a':{'name':'地點','lat':23.5,'lon':121.0,'elevation':3000}}
  t=dt.datetime.now(dt.timezone.utc);day=(t+dt.timedelta(hours=8)).date().isoformat()+'T00:00'
  models={m:{} for m in w.MODELS};models['ecmwf_ifs'][day]=[0,2,1,5,10,0,1]
  self.doc={'schema':1,'timezone':'Asia/Taipei','columns':w.COLS,'generated_at':t.isoformat(),'models':w.MODELS,'points':{'a':{'point':self.points['a'],'grid':{'lat':23.5,'lon':121.0},'retrieved_at':t.isoformat(),'models':models}}}
 def row(self,d):return next(iter(d['points']['a']['models']['ecmwf_ifs'].values()))
 def invalid(self,mut):
  d=copy.deepcopy(self.doc);mut(d)
  with self.assertRaises(ValueError):w.validate(d,self.points)
 def test_valid_with_missing_models(self):self.assertEqual(w.validate(self.doc,self.points)['rows']['ecmwf_ifs'],1)
 def test_missing_point(self):self.invalid(lambda d:d['points'].clear())
 def test_missing_model_key(self):self.invalid(lambda d:d['points']['a']['models'].pop('icon_global'))
 def test_bad_unit_values(self):self.invalid(lambda d:self.row(d).__setitem__(2,-1))
 def test_reversed_temperature(self):self.invalid(lambda d:self.row(d).__setitem__(0,20))
 def test_nan(self):self.invalid(lambda d:self.row(d).__setitem__(4,float('nan')))
 def test_wrong_grid(self):self.invalid(lambda d:d['points']['a']['grid'].__setitem__('lat',25.0))
 def test_stale_retrieval(self):self.invalid(lambda d:d['points']['a'].__setitem__('retrieved_at','2020-01-01T00:00:00+00:00'))
 def test_incomplete_short_range(self):self.invalid(lambda d:self.row(d).__setitem__(3,None))
 def test_unsupported_model_gusts(self):
  d={'hourly':{'time':['2027-01-01T00:00'],'wind_gusts_10m_ecmwf_aifs025_single':[None]},'hourly_units':{'wind_gusts_10m_ecmwf_aifs025_single':'undefined'}}
  w.validate_hourly(d)
  d['hourly']['wind_gusts_10m_ecmwf_aifs025_single']=[5]
  with self.assertRaises(RuntimeError):w.validate_hourly(d)
 def test_aggregation_previous_hour(self):
  h={'time':['2027-01-01T00:00','2027-01-01T01:00','2027-01-01T02:00','2027-01-01T03:00']}
  for var,values in [('temperature_2m',[0,1,2,3]),('precipitation',[100,1,2,3]),('wind_speed_10m',[4,5,6,7]),('wind_gusts_10m',[5,6,7,8]),('snowfall',[100,1,2,3]),('weather_code',[1,2,3,4])]:
   h[var+'_ecmwf_ifs']=values
  row=w.aggregate(h,'ecmwf_ifs')['2027-01-01T00:00']
  self.assertEqual(row,[0,2,6,6,7,6,3])
 def test_negative_source_samples_are_missing_not_zero(self):
  h={'time':['2027-01-12T00:00','2027-01-12T01:00','2027-01-12T02:00','2027-01-12T03:00']}
  m='ecmwf_aifs025_single'
  for var,values in [('temperature_2m',[-5,-2,-1,0]),('precipitation',[0,0.4,-0.02,0.3]),('wind_speed_10m',[-0.1,5,6,7]),('wind_gusts_10m',[2,3,-0.1,4]),('snowfall',[0,0,-0.02,0.1]),('weather_code',[1,2,3,4])]:h[var+'_'+m]=values
  row=w.aggregate(h,m)['2027-01-12T00:00']
  self.assertEqual(row,[-5,-1,None,None,None,None,3])
  self.assertEqual(len(w.negative_samples(h)),4)
 def test_valid_zero_is_not_missing(self):
  h={'time':['2027-01-12T00:00','2027-01-12T01:00','2027-01-12T02:00','2027-01-12T03:00']}
  for v in w.V[1:5]:h[v+'_ecmwf_ifs']=[0,0,0,0]
  self.assertEqual(w.aggregate(h,'ecmwf_ifs')['2027-01-12T00:00'][2:6],[0,0,0,0])
  self.assertEqual(w.negative_samples(h),[])
 def test_transient_timeout_recovers_same_batch(self):
  with patch.object(w,'fetch_batch',side_effect=[urllib.error.URLError(TimeoutError('handshake')),TimeoutError('read'),['ok']]) as f,patch.object(w.time,'sleep') as sleep:
   self.assertEqual(w.fetch_batch_with_timeout_retry(['a']),['ok']);self.assertEqual(f.call_count,3);self.assertEqual([x.args for x in sleep.call_args_list],[(5,),(15,)]);self.assertTrue(all(x.args==(['a'],) for x in f.call_args_list))
 def test_timeout_stops_after_three_attempts(self):
  with patch.object(w,'fetch_batch',side_effect=TimeoutError('network')) as f,patch.object(w.time,'sleep'):
   with self.assertRaises(TimeoutError):w.fetch_batch_with_timeout_retry([])
   self.assertEqual(f.call_count,3)
 def test_http_errors_and_invalid_data_never_retried(self):
  for e in (urllib.error.HTTPError('https://example.invalid',429,'limit',None,None),urllib.error.HTTPError('https://example.invalid',403,'denied',None,None),urllib.error.URLError('certificate verify failed'),ValueError('invalid payload')):
   with self.subTest(e=e),patch.object(w,'fetch_batch',side_effect=e) as f,patch.object(w.time,'sleep') as sleep:
    with self.assertRaises(type(e)):w.fetch_batch_with_timeout_retry([])
    self.assertEqual(f.call_count,1);sleep.assert_not_called()
if __name__=='__main__':unittest.main()
