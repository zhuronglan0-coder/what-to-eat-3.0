from flask import Flask, request, jsonify
import urllib.request, urllib.parse, ssl, json, os, re, concurrent.futures

AMAP_KEY = os.environ.get('AMAP_KEY', '')
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

JUNK_WORDS = [
    '公司','有限公司','集团','停车','物业','超市','便利店','银行','医院','药房','药店','公厕','厕所','派出所',
    '街道','居委会','村委会','政府','法院','税务','幼儿园','培训','教育','酒店','宾馆','旅馆','住宿','客房',
    '如家','汉庭','全季','洗浴','桑拿','KTV','网吧','会所','歌厅','造型','美发','理发','棋牌','麻将',
    '加油站','充电站','汽修','洗车','4S','二手车','五金','建材','装饰','房产','中介','地产',
    '烟酒','彩票','福彩','体彩','福利','充电','怪兽充电','文化传播','文化传媒',
    '商城','商业广场','商业街','刻章','出行','滴滴','招商','写字楼','大厦','售楼','租售','租赁',
    '投资','理财','保险','基金','公交站','地铁站','数码','移动','联通','电信','交叉口','中国移动','中国联通','中国电信',
]

def _call(url):
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as r:
        return json.loads(r.read())

def _is_junk(poi):
    name, ptype = poi.get('name',''), poi.get('type','')
    c = name + ptype
    if any(w in c for w in JUNK_WORDS): return True
    food = ['餐','饭','面','粉','菜','锅','烤','肉','粥','堡','虾','蟹','鱼','鸡','鸭','牛','羊','猪','卤','炸','蒸','煮','串','饼','包','饺','馄饨','汤','糕','甜品','咖啡','茶','奶','饮','冰','酒','吧','厨','食','味','香','辣','麻']
    if len(name) <= 5 and (name.endswith('路') or name.endswith('街') or name.endswith('道') or '交叉口' in name):
        if not any(k in name for k in food): return True
    return False

app = Flask(__name__)

# 读取 index.html（相对于项目根目录）
import pathlib
_html = pathlib.Path(__file__).parent.parent / 'index.html'
try:
    INDEX_HTML = _html.read_text(encoding='utf-8')
except Exception:
    INDEX_HTML = '<h1>🍔 等下吃什么？</h1><p>页面加载失败，请检查部署。</p>'

@app.route('/')
def index():
    return INDEX_HTML

@app.route('/health')
def health():
    return jsonify({'status':'ok'})

@app.route('/api/location')
def api_location():
    result = {'status':'1','province':'','city':'','district':'','township':'','address':'','rectangle':''}
    try:
        ip_d = json.loads(urllib.request.urlopen(urllib.request.Request('http://ip-api.com/json/'), timeout=5).read())
        pub_ip = ip_d.get('query','')
        amap = _call(f'https://restapi.amap.com/v3/ip?key={AMAP_KEY}&ip={pub_ip}')
        if amap.get('status')=='1' and amap.get('rectangle'):
            rect = amap['rectangle']; result['rectangle'] = rect
            result['province'] = amap.get('province',''); result['city'] = amap.get('city','')
            rs = rect.split(';'); p1 = rs[0].split(','); p2 = rs[1].split(',') if len(rs)>1 else p1
            clng = (float(p1[0])+float(p2[0]))/2; clat = (float(p1[1])+float(p2[1]))/2
            rev = _call(f'https://restapi.amap.com/v3/geocode/regeo?key={AMAP_KEY}&location={clng},{clat}&output=JSON')
            if rev.get('status')=='1' and rev.get('regeocode'):
                comp = rev['regeocode'].get('addressComponent',{})
                result['district'] = comp.get('district',''); result['township'] = comp.get('township','')
                st = comp.get('streetNumber',{}).get('street',''); nb = comp.get('streetNumber',{}).get('number','')
                pts = [comp.get('province',''), comp.get('city',''), comp.get('district',''), comp.get('township',''), st, nb]
                result['address'] = ''.join(p for p in pts if p)
        else: result['status']='0'; result['info']=amap.get('info','fail')
    except Exception as e: result['status']='0'; result['info']=str(e)
    return jsonify(result)

@app.route('/api/restaurants')
def api_restaurants():
    lng = request.args.get('lng',''); lat = request.args.get('lat','')
    if not lng or not lat: return jsonify({'error':'missing lng/lat'}),400
    rest_url = f"https://restapi.amap.com/v3/place/around?key={AMAP_KEY}&location={lng},{lat}&types=050100|050200|050300|050400|050800&radius=1000&offset=25&page=1&extensions=all"
    cafe_url = f"https://restapi.amap.com/v3/place/around?key={AMAP_KEY}&location={lng},{lat}&keywords={urllib.parse.quote('奶茶|咖啡|甜品|烘焙|冰淇淋|冷饮|冰沙|糖水|柠檬茶|果汁|酸奶')}&types=050500|050600|050700&radius=1000&offset=25&page=1&extensions=all"
    try:
        all_p, seen = [], set()
        for url, src in [(rest_url,'rest'),(cafe_url,'cafe')]:
            try:
                data = _call(url)
                for p in data.get('pois') or []:
                    if p.get('id') and p['id'] not in seen:
                        seen.add(p['id']); p['_source']=src; all_p.append(p)
            except: pass
        all_p = [p for p in all_p if not _is_junk(p)]
        all_p.sort(key=lambda p: float(p.get('distance',9999)))
        return jsonify({'status':'1','pois':all_p[:50],'count':len(all_p[:50])})
    except Exception as e:
        return jsonify({'error':str(e)}),500

@app.route('/api/suggest')
def api_suggest():
    kw = request.args.get('kw','')
    if not kw: return jsonify({'error':'missing kw'}),400
    data = _call(f"https://restapi.amap.com/v3/assistant/inputtips?key={AMAP_KEY}&keywords={urllib.parse.quote(kw)}&output=JSON")
    return jsonify(data)

@app.route('/api/geocode')
def api_geocode():
    addr = request.args.get('address','')
    if not addr: return jsonify({'error':'missing address'}),400
    m = re.match(r'^([\d.]+),([\d.]+)$', addr.strip())
    if m:
        lng, lat = m.group(1), m.group(2)
        rev = _call(f"https://restapi.amap.com/v3/geocode/regeo?key={AMAP_KEY}&location={lng},{lat}&output=JSON")
        if rev.get('status')=='1' and rev.get('regeocode'):
            fmt = rev['regeocode'].get('formatted_address', addr)
            return jsonify({'status':'1','geocodes':[{'formatted_address':fmt,'location':f'{lng},{lat}'}]})
        return jsonify({'status':'0','info':'逆地理编码失败'})
    data = _call(f"https://restapi.amap.com/v3/geocode/geo?key={AMAP_KEY}&address={urllib.parse.quote(addr)}&output=JSON")
    return jsonify(data)
