"""Public, non-commercial weather refresh, exact v29 site-point manifest. No personal data, API keys, or stale-value merging."""
import argparse,datetime as dt,gzip,json,math,pathlib,re,time,urllib.parse,urllib.request,urllib.error
MODELS={
 'ecmwf_ifs':{'label':'ECMWF IFS','native':'1/3/6h','kind':'物理'},
 'ecmwf_aifs025_single':{'label':'ECMWF AIFS','native':'6h','kind':'AI'},
 'gfs_global':{'label':'NOAA GFS','native':'1/3h','kind':'物理'},
 'icon_global':{'label':'DWD ICON','native':'1/3h','kind':'物理'},
 'ncep_aigfs025':{'label':'NOAA AIGFS','native':'6h','kind':'AI'},
 'ncep_aigefs025_ensemble_mean':{'label':'NOAA AIGEFS','native':'6h','kind':'AI集合平均'},
 'ncep_hgefs025_ensemble_mean':{'label':'NOAA HGEFS','native':'6h','kind':'混合集合平均'},
}
V=['temperature_2m','precipitation','wind_speed_10m','wind_gusts_10m','snowfall','weather_code']
def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def valid(vals):return len(vals)==3 and all(isinstance(v,(float,int)) and not isinstance(v,bool) and math.isfinite(v) for v in vals)
def valid_nonnegative(vals):return valid(vals) and all(v>=0 for v in vals)
def negative_samples(h):
 # Preserve source anomalies for traceability; invalid samples are never zero-filled.
 issues=[]
 for model in MODELS:
  for var in V[1:5]:
   for i,v in enumerate(h.get(var+'_'+model,[])):
    if isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) and v<0:
     issues.append({'kind':'negative_source_value','model':model,'variable':var,'time':h['time'][i] if i<len(h['time']) else None,'value':v})
 return issues
def aggregate(h,model):
 ts=h['time']; idx={v:i for i,v in enumerate(ts)}; rows={}
 for start in ts:
  if int(start[-5:-3])%3!=0:continue
  base=dt.datetime.fromisoformat(start)
  # precip/snow are previous hour amounts; aggregate (start,start+3] precisely.
  times=[(base+dt.timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M') for i in (1,2,3)]
  instant=[(base+dt.timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M') for i in (0,1,2)]
  def get(v,stamps):
   arr=h.get(v+'_'+model,[]);return [arr[idx[t]] if t in idx and idx[t]<len(arr) else None for t in stamps]
  t=get(V[0],instant);rain=get(V[1],times);wind=get(V[2],instant);gust=get(V[3],instant);snow=get(V[4],times);wx=get(V[5],instant)
  row=[round(min(t),1) if valid(t) else None,round(max(t),1) if valid(t) else None,round(sum(rain),2) if valid_nonnegative(rain) else None,round(max(wind),1) if valid_nonnegative(wind) else None,round(max(gust),1) if valid_nonnegative(gust) else None,round(sum(snow),2) if valid_nonnegative(snow) else None,int(max(wx)) if valid(wx) else None]
  if any(x is not None for x in row):rows[start]=row
 return rows
def validate_hourly(datum):
 units=datum.get('hourly_units',{})
 expected={'temperature_2m':'°C','precipitation':'mm','wind_speed_10m':'m/s','wind_gusts_10m':'m/s','snowfall':'cm','weather_code':'wmo code'}
 for m in MODELS:
  for name,unit in expected.items():
   key=name+'_'+m
   vals=datum.get('hourly',{}).get(key,[])
   # API uses 'undefined' for unsupported variables; only allow it when every value is null.
   if vals and any(v is not None for v in vals) and units.get(key)!=unit:
    raise RuntimeError('unexpected API unit: '+key)
 stamps=datum['hourly']['time']
 if len(stamps)!=len(set(stamps)) or stamps!=sorted(stamps):raise RuntimeError('duplicate or unsorted forecast time')

def fetch_batch(items):
 q=dict(latitude=','.join(str(p['lat']) for _,_,p in items),longitude=','.join(str(p['lon']) for _,_,p in items),models=','.join(MODELS),hourly=','.join(V),timezone='Asia/Taipei',forecast_days=16,wind_speed_unit='ms',temperature_unit='celsius',precipitation_unit='mm')
 elevations=[p.get('forecast_elevation_m',p['elevation']) for _,_,p in items]
 if all(e is not None for e in elevations):q['elevation']=','.join(map(str,elevations))
 elif any(e is not None for e in elevations):raise ValueError('mixed known/DEM elevation batch')
 url='https://api.open-meteo.com/v1/forecast?'+urllib.parse.urlencode(q)
 req=urllib.request.Request(url,headers={'User-Agent':'LuluHikingWeather/1.0 (+https://jeffery0708.github.io/lulu-hiking/)'})
 with urllib.request.urlopen(req,timeout=90) as r:d=json.load(r)
 if isinstance(d,dict):d=[d]
 if len(d)!=len(items):raise RuntimeError('location count mismatch')
 fetched=now()
 out=[]
 for (route,key,p),datum in zip(items,d):
  if datum.get('utc_offset_seconds')!=28800:raise RuntimeError('timezone mismatch')
  validate_hourly(datum)
  out.append((route,key,{'point':p,'grid':{'lat':datum['latitude'],'lon':datum['longitude'],'elevation':datum.get('elevation')},'retrieved_at':fetched,'quality_issues':negative_samples(datum['hourly']),'models':{m:aggregate(datum['hourly'],m) for m in MODELS}}))
 return out
UTC=dt.timezone.utc
ROUTES={'g13':22,'g16':94}
COLS=['temperature_min_c','temperature_max_c','precipitation_mm_3h','wind_max_ms','gust_max_ms','snowfall_cm_3h','weather_code_max']
def embedded(html,ident):
 m=re.search(r'<script id="'+re.escape(ident)+r'"[^>]*>(.*?)</script>',html,re.S)
 if not m:raise ValueError('public manifest unavailable: '+ident)
 return json.loads(m.group(1))
def points_from_site(index:pathlib.Path):
 outer=index.read_text(encoding='utf-8')
 inner=embedded(outer,'g13-data')
 result={'g13':embedded(inner,'lulu-weather-points'),'g16':embedded(outer,'lulu-weather-points')}
 for r,n in ROUTES.items():
  if len(result[r])!=n:raise ValueError('route node count changed; explicitly review manifest')
  for k,p in result[r].items():
   if not 21<=p['lat']<=26 or not 119<=p['lon']<=123:raise ValueError('coordinates out of bounds')
   if p.get('elevation') is not None and not 0<=p['elevation']<=4000:raise ValueError('elevation out of bounds')
   if 'forecast_elevation_m' in p and (not 0<=p['forecast_elevation_m']<=4000 or not p.get('forecast_elevation_source')):raise ValueError('forecast elevation source/value invalid')
   if p['name']=='對觀':raise ValueError('canonical label must be 對關')
 return result
def validate(doc,points):
 if doc['schema']!=1 or doc['timezone']!='Asia/Taipei' or doc['columns']!=COLS:raise ValueError('schema mismatch')
 if set(doc['points'])!=set(points):raise ValueError('partial coverage, not publishing')
 if set(doc['models'])!=set(MODELS):raise ValueError('model roster changed')
 counts={m:0 for m in MODELS};complete={m:0 for m in MODELS}
 date=dt.datetime.fromisoformat(doc['generated_at'])
 if date.tzinfo is None:raise ValueError('no timestamp zone')
 today=(date+dt.timedelta(hours=8)).date()
 for k,entry in doc['points'].items():
  if entry['point']!=points[k]:raise ValueError('manifest drift')
  grid=entry['grid'];p=points[k]
  if p.get('forecast_elevation_m') is not None and grid.get('elevation')!=p['forecast_elevation_m']:raise ValueError('forecast target elevation mismatch: '+k)
  if p.get('elevation_status')=='dem_estimate' and (not isinstance(grid.get('elevation'),(int,float)) or isinstance(grid.get('elevation'),bool) or not math.isfinite(grid['elevation']) or not -100<=grid['elevation']<=4500):raise ValueError('DEM estimate missing or invalid: '+k)
  if abs(grid['lat']-p['lat'])>.5 or abs(grid['lon']-p['lon'])>.5:raise ValueError('grid out of bounds')
  t=dt.datetime.fromisoformat(entry['retrieved_at'])
  if not dt.timedelta(seconds=-1)<=date-t<=dt.timedelta(minutes=20):raise ValueError('mixed retrieval timestamp')
  if set(entry['models'])!=set(MODELS):raise ValueError('missing model not explicit')
  good=0
  for model,rows in entry['models'].items():
   for stamp,row in rows.items():
    parsed=dt.datetime.fromisoformat(stamp)
    if parsed.date()<today or parsed.date()>today+dt.timedelta(days=15) or parsed.hour%3 or parsed.minute:raise ValueError('invalid forecast time')
    if not isinstance(row,list) or len(row)!=7:raise ValueError('wrong row length')
    if any(x is not None and (isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x)) for x in row):raise ValueError('invalid numeric value')
    if row[0] is not None and row[1] is not None and row[0]>row[1]:raise ValueError('reversed temperature')
    if any(x is not None and x<0 for x in row[2:6]):raise ValueError('negative rain/wind/snow')
    counts[model]+=1
    if all(x is not None for x in row[:4]):
     complete[model]+=1
     if 'ensemble_mean' not in model and parsed.date()<=today+dt.timedelta(days=1):good+=1
  if good==0:raise ValueError(f'no complete deterministic short-range forecasts at {k}')
 return {'rows':counts,'complete':complete}
def verify_existing(index,out):
 pts=points_from_site(index)
 for r,points in pts.items():
  doc=json.loads(gzip.decompress((out/f'weather-latest-{r}.json.gz').read_bytes()))
  age=dt.datetime.now(UTC)-dt.datetime.fromisoformat(doc['generated_at'])
  if age<dt.timedelta(minutes=-1) or age>=dt.timedelta(hours=18):raise ValueError(f'{r} snapshot stale or invalid')
  metrics=validate(doc,points)
  print('verified',r,doc['generated_at'],len(doc['points']),metrics,flush=True)
def fetch_batch_with_timeout_retry(batch):
 # Only retry genuine timeouts from the same upstream endpoint. Never retry HTTP
 # errors, access/rate restrictions, TLS verification errors or invalid data.
 for attempt in range(3):
  try:
   return fetch_batch(batch)
  except (TimeoutError, urllib.error.URLError) as exc:
   if isinstance(exc,urllib.error.HTTPError):raise
   reason=exc.reason if isinstance(exc,urllib.error.URLError) else exc
   if not isinstance(reason,TimeoutError) or attempt==2:raise
   delay=(5,15)[attempt]
   print(f'Upstream timeout; retrying current batch in {delay}s ({attempt+1}/2)',flush=True)
   time.sleep(delay)

def refresh(index,out):
 pts=points_from_site(index)
 items=[(r,k,p) for r,x in pts.items() for k,p in x.items()]
 result={r:{} for r in pts}
 known=[x for x in items if x[2].get('forecast_elevation_m',x[2]['elevation']) is not None]
 dem=[x for x in items if x[2].get('forecast_elevation_m',x[2]['elevation']) is None]
 batches=[grp[i:i+8] for grp in (known,dem) for i in range(0,len(grp),8)]
 for i,batch in enumerate(batches):
  # Bounded same-endpoint retry only for network timeouts.
  rows=fetch_batch_with_timeout_retry(batch)
  if len(rows)!=len(batch):raise ValueError('partial response')
  for r,k,data in rows:
   if k in result[r]:raise ValueError('duplicate node')
   result[r][k]=data
  print(f'batch {i+1}: {len(rows)} points',flush=True)
  if i+1<len(batches):time.sleep(2)
 docs={};metrics={}
 for r,entries in result.items():
  errors=[]
  for k,e in entries.items():
   errors.extend({'id':k,**issue} for issue in e.get('quality_issues',[]))
   for m,rows in e['models'].items():
    if not rows:errors.append({'id':k,'kind':'model_unavailable','model':m})
  doc={'schema':1,'source':'Open-Meteo; CC BY 4.0; model-specific native cadence, interpolated hourly then aggregated to 3h; model initialization not supplied','generated_at':now(),'timezone':'Asia/Taipei','columns':COLS,'models':MODELS,'expected_points':len(pts[r]),'errors':errors,'points':entries}
  metrics[r]=validate(doc,pts[r]);docs[r]=doc
 out.mkdir(parents=True,exist_ok=True)
 for r,doc in docs.items():
  raw=(json.dumps(doc,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n').encode()
  target=out/f'weather-latest-{r}.json.gz'
  tmp=target.with_suffix('.tmp');tmp.write_bytes(gzip.compress(raw,compresslevel=6,mtime=0));tmp.replace(target)
  loaded=json.loads(gzip.decompress(target.read_bytes()));assert loaded==doc
  print(r,len(doc['points']),doc['generated_at'],metrics[r],flush=True)
 return metrics
if __name__=='__main__':
 p=argparse.ArgumentParser()
 p.add_argument('--index',type=pathlib.Path,required=True)
 p.add_argument('--out',type=pathlib.Path,required=True)
 p.add_argument('--verify-only',action='store_true')
 a=p.parse_args()
 verify_existing(a.index,a.out) if a.verify_only else refresh(a.index,a.out)
