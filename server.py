#!/usr/bin/env python3
"""等下吃什么 - 本地服务器 + 高德API代理"""
import http.server
import json
import urllib.request
import urllib.parse
import ssl
import os

# 静态文件目录 = server.py 所在目录
STATIC_DIR = os.path.dirname(os.path.abspath(__file__))

# SSL 上下文
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

# 🔑 高德 Key（优先读环境变量，本地开发可设 fallback）
AMAP_KEY = os.environ.get('AMAP_KEY', '替换为你的Key')
PORT = int(os.environ.get('PORT', 8888))

class ProxyHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=STATIC_DIR, **kwargs)
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        # 健康检查（部署平台需要）
        if path == '/health':
            self._json(200, {'status': 'ok'})
            return

        # IP 定位：使用高德 IP 定位 API
        if path == '/api/location':
            result = {'status': '1', 'province': '', 'city': '', 'district': '', 'township': '', 'address': '', 'rectangle': ''}
            try:
                # 先获取公网 IP
                ip_req = urllib.request.Request('http://ip-api.com/json/')
                ip_data = json.loads(urllib.request.urlopen(ip_req, timeout=5).read())
                public_ip = ip_data.get('query', '')
                # 高德 IP 定位
                amap_url = f'https://restapi.amap.com/v3/ip?key={AMAP_KEY}&ip={public_ip}'
                amap_data = json.loads(urllib.request.urlopen(urllib.request.Request(amap_url), timeout=8, context=SSL_CTX).read())
                if amap_data.get('status') == '1' and amap_data.get('rectangle'):
                    rect = amap_data['rectangle']
                    result['rectangle'] = rect
                    result['province'] = amap_data.get('province', '')
                    result['city'] = amap_data.get('city', '')
                    result['adcode'] = amap_data.get('adcode', '')
                    # 用矩形中心点反查详细地址
                    rects = rect.split(';')
                    lng1, lat1 = rects[0].split(',')
                    lng2, lat2 = rects[1].split(',') if len(rects) > 1 else (lng1, lat1)
                    center_lng = (float(lng1) + float(lng2)) / 2
                    center_lat = (float(lat1) + float(lat2)) / 2
                    # 逆地理编码获取详细地址
                    rev_url = f'https://restapi.amap.com/v3/geocode/regeo?key={AMAP_KEY}&location={center_lng},{center_lat}&output=JSON'
                    rev_data = json.loads(urllib.request.urlopen(urllib.request.Request(rev_url), timeout=5, context=SSL_CTX).read())
                    if rev_data.get('status') == '1' and rev_data.get('regeocode'):
                        comp = rev_data['regeocode'].get('addressComponent', {})
                        result['district'] = comp.get('district', '')
                        result['township'] = comp.get('township', '')
                        street = comp.get('streetNumber', {}).get('street', '')
                        number = comp.get('streetNumber', {}).get('number', '')
                        parts = [comp.get('province',''), comp.get('city',''), comp.get('district',''), comp.get('township',''), street, number]
                        result['address'] = ''.join(p for p in parts if p)
                else:
                    raise Exception(amap_data.get('info', '高德IP定位失败'))
            except Exception as e:
                result['status'] = '0'
                result['info'] = str(e)
            self._json(200, result)
            return

        # 代理高德周边搜索
        if path == '/api/restaurants':
            qs = urllib.parse.parse_qs(parsed.query)
            lng = qs.get('lng', [''])[0]
            lat = qs.get('lat', [''])[0]
            if not lng or not lat:
                self._json(400, {'error': '缺少 lng/lat 参数'})
                return

            # 策略：并行搜索两次
            # 高德 POI 分类：只有 05xxxx 是餐饮服务，其余都不是
            # 050100=中餐 050200=外国餐厅 050300=快餐 050400=休闲 050500=咖啡 050600=茶艺 050700=甜品 050800=糕饼
            rest_types = '050100|050200|050300|050400|050800'
            rest_url = f'https://restapi.amap.com/v3/place/around?key={AMAP_KEY}&location={lng},{lat}&radius=1000&types={rest_types}&offset=25&page=1&extensions=all'

            # 咖啡奶茶：050500(咖啡)+050600(茶)+050700(甜品)，同时加关键词兜底
            cafe_types = '050500|050600|050700'
            cafe_keywords = urllib.parse.quote('奶茶|咖啡|茶|甜品|烘焙|冰淇淋|冷饮|冰沙|糖水|柠檬茶|果汁|酸奶|星巴克|瑞幸|喜茶|蜜雪|茶颜|古茗|奈雪|一点点|coco|都可|MANNER|库迪|挪瓦|代数学家')
            cafe_url = f'https://restapi.amap.com/v3/place/around?key={AMAP_KEY}&location={lng},{lat}&keywords={cafe_keywords}&types={cafe_types}&radius=1000&offset=25&page=1&extensions=all'

            try:
                merged = self._fetch_merged(rest_url, cafe_url)
                self._json(200, {'status': '1', 'pois': merged, 'count': len(merged)})
            except Exception as e:
                self._json(500, {'error': str(e)})
            return

        # 地址搜索提示（输入联想）
        if path == '/api/suggest':
            qs = urllib.parse.parse_qs(parsed.query)
            kw = qs.get('kw', [''])[0]
            if not kw:
                self._json(400, {'error': '缺少 kw 参数'})
                return
            url = f'https://restapi.amap.com/v3/assistant/inputtips?key={AMAP_KEY}&keywords={urllib.parse.quote(kw)}&output=JSON'
            self._proxy(url)
            return

        # 地理编码（地址 → 坐标）
        if path == '/api/geocode':
            qs = urllib.parse.parse_qs(parsed.query)
            addr = qs.get('address', [''])[0]
            if not addr:
                self._json(400, {'error': '缺少 address 参数'})
                return
            # 检测输入是否为坐标（如 "120.602,31.3093"），自动走逆地理编码
            import re
            coord_match = re.match(r'^([\d.]+),([\d.]+)$', addr.strip())
            if coord_match:
                # 逆地理编码：坐标 → 地址
                url = f'https://restapi.amap.com/v3/geocode/regeo?key={AMAP_KEY}&location={coord_match.group(1)},{coord_match.group(2)}&output=JSON'
                try:
                    req = urllib.request.Request(url)
                    rev_data = json.loads(urllib.request.urlopen(req, timeout=5, context=SSL_CTX).read())
                    if rev_data.get('status') == '1' and rev_data.get('regeocode'):
                        formatted = rev_data['regeocode'].get('formatted_address', addr)
                        location = f"{coord_match.group(1)},{coord_match.group(2)}"
                        # 转成 geo 接口的统一格式
                        self._json(200, {'status': '1', 'geocodes': [{'formatted_address': formatted, 'location': location}]})
                    else:
                        self._json(200, {'status': '0', 'info': '逆地理编码失败'})
                except Exception as e:
                    self._json(500, {'error': str(e)})
            else:
                url = f'https://restapi.amap.com/v3/geocode/geo?key={AMAP_KEY}&address={urllib.parse.quote(addr)}&output=JSON'
                self._proxy(url)
            return

        # 默认：静态文件
        super().do_GET()

    def _fetch_amap(self, url):
        """调用高德 API 并返回解析后的 JSON"""
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as resp:
            return json.loads(resp.read())

    def _fetch_merged(self, rest_url, cafe_url):
        """并行获取餐厅 + 咖啡奶茶，去重合并"""
        import concurrent.futures
        all_pois = []
        seen_ids = set()

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            futures = {
                executor.submit(self._fetch_amap, rest_url): 'rest',
                executor.submit(self._fetch_amap, cafe_url): 'cafe',
            }
            for future in concurrent.futures.as_completed(futures):
                source = futures[future]
                try:
                    data = future.result()
                    for poi in (data.get('pois') or []):
                        pid = poi.get('id')
                        if pid and pid not in seen_ids:
                            seen_ids.add(pid)
                            # 标记来源，方便前端区分
                            poi['_source'] = source
                            all_pois.append(poi)
                except Exception as e:
                    print(f'  ⚠️ {source} 搜索失败: {e}')

        # 按距离排序
        # 过滤非餐厅 + 去重
        all_pois = [p for p in all_pois if not self._is_junk(p)]
        all_pois.sort(key=lambda p: float(p.get('distance', 9999)))
        return all_pois[:50]

    _JUNK_WORDS = [
        '公司', '有限公司', '集团', '停车', '物业', '超市', '便利店',
        '银行', '医院', '药房', '药店', '公厕', '厕所', '派出所',
        '街道', '居委会', '村委会', '政府', '法院', '税务',
        '幼儿园', '培训', '教育',
        '酒店', '宾馆', '旅馆', '住宿', '客房', '如家', '汉庭', '全季',
        '洗浴', '桑拿', 'KTV', '网吧', '会所', '歌厅', '造型', '美发', '理发', '棋牌', '麻将',
        '加油站', '充电站', '汽修', '洗车', '4S', '二手车',
        '五金', '建材', '装饰', '房产', '中介', '地产',
        '烟酒', '彩票', '福彩', '体彩', '福利',
        '充电', '怪兽充电', '文化传播', '文化传媒',
        '商城', '商业广场', '商业街', '刻章', '出行', '滴滴',
        '招商', '写字楼', '大厦', '售楼', '租售', '租赁',
        '投资', '理财', '保险', '基金',
        '公交站', '地铁站', '数码', '移动', '联通', '电信',
        '交叉口', '中国移动', '中国联通', '中国电信',
    ]

    def _is_junk(self, poi):
        name = poi.get('name', '')
        ptype = poi.get('type', '')
        combined = name + ptype
        # 黑名单关键词
        if any(w in combined for w in self._JUNK_WORDS):
            return True
        # 纯路名/地名：名字短且以路/街/大道/交叉口结尾，且不含餐饮关键词
        food_keys = ['餐', '饭', '面', '粉', '菜', '锅', '烤', '肉', '粥', '堡', '虾',
                     '蟹', '鱼', '鸡', '鸭', '牛', '羊', '猪', '卤', '炸', '蒸', '煮',
                     '串', '饼', '包', '饺', '馄饨', '汤', '糕', '甜品', '咖啡', '茶',
                     '奶', '饮', '冰', '酒', '吧', '厨', '食', '味', '香', '辣', '麻']
        if len(name) <= 5 and (name.endswith('路') or name.endswith('街') or name.endswith('道') or '交叉口' in name):
            if not any(k in name for k in food_keys):
                return True
        return False

    def _proxy(self, url):
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as resp:
                data = resp.read()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(data)
        except Exception as e:
            self._json(500, {'error': str(e)})

    def _json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Cache-Control', 'no-cache')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        # 精简日志
        if '/api/' in str(args[0]):
            print(f'  → {args[0]}')

print(f'🍔 等下吃什么 服务已启动: http://localhost:{PORT}')
print(f'   按 Ctrl+C 停止')
http.server.HTTPServer(('0.0.0.0', PORT), ProxyHandler).serve_forever()
