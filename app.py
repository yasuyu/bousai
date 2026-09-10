from flask import Flask, jsonify, request, render_template, session, redirect, url_for
from urllib.parse import quote, urlparse, urljoin
from functools import wraps
import json
import os
import urllib.request
from datetime import datetime, timedelta, timezone
from math import atan2, cos, radians, sin, sqrt

# app.py はプロジェクト直下に置く。
# 実体（templates / static / data）は bousai_app/ 配下にあるので、そこを参照する。
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(BASE_DIR, 'bousai_app')

app = Flask(
    __name__,
    template_folder=os.path.join(APP_DIR, 'templates'),
    static_folder=os.path.join(APP_DIR, 'static'),
)
app.secret_key = 'your-secret-key-here'
app.jinja_env.globals.update(max=max, min=min)

# 管理者認証情報
ADMIN_CREDENTIALS = {
    'admin': '123'
}

# ────────────────────────────────
# 気象警報・注意報設定
PREFECTURE_CODE = "020000"  # 青森県
AREA_NAME = "青森市"

# 気象庁の青森市の市区町村コード
AREA_CODE = "0220100"

WARNING_URL = (
    f"https://www.jma.go.jp/bosai/warning/data/r8/{PREFECTURE_CODE}.json"
)

JST = timezone(timedelta(hours=9))

# 警報・注意報のコード一覧
WARNING_CODES = {
    "00": "解除",
    "02": "暴風雪警報",
    "03": "レベル3大雨警報",
    "04": "洪水警報",
    "05": "暴風警報",
    "06": "大雪警報",
    "07": "波浪警報",
    "08": "レベル3高潮警報",
    "09": "レベル3土砂災害警報",
    "10": "レベル2大雨注意報",
    "12": "大雪注意報",
    "13": "風雪注意報",
    "14": "雷注意報",
    "15": "強風注意報",
    "16": "波浪注意報",
    "17": "融雪注意報",
    "18": "洪水注意報",
    "19": "レベル2高潮注意報",
    "20": "濃霧注意報",
    "21": "乾燥注意報",
    "22": "なだれ注意報",
    "23": "低温注意報",
    "24": "霜注意報",
    "25": "着氷注意報",
    "26": "着雪注意報",
    "27": "その他の注意報",
    "29": "レベル2土砂災害注意報",
    "32": "暴風雪特別警報",
    "33": "レベル5大雨特別警報",
    "35": "暴風特別警報",
    "36": "大雪特別警報",
    "37": "波浪特別警報",
    "38": "レベル5高潮特別警報",
    "39": "レベル5土砂災害特別警報",
    "43": "レベル4大雨危険警報",
    "48": "レベル4高潮危険警報",
    "49": "レベル4土砂災害危険警報"
}

# ────────────────────────────────
# サンプルデータの読み込み
DATA_FILE = os.path.join(APP_DIR, 'data', 'shelters.json')
INSTRUCTIONS_FILE = os.path.join(APP_DIR, 'data', 'instructions.json')
HAZARD_AREAS_FILE = os.path.join(APP_DIR, 'data', 'hazard_areas.json')
SEARCH_CONDITION_KEYS = [
    'has_availability',
    'wheelchair_accessible',
    'multipurpose_toilet',
    'nursing_room',
    'medical_space'
]

def load_json(path, default):
    """JSONファイルを読み込む（存在しない・壊れている場合は default を返す）"""
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default

shelters = load_json(DATA_FILE, [])
hazard_areas = load_json(HAZARD_AREAS_FILE, {"type": "FeatureCollection", "features": []})
instructions = load_json(INSTRUCTIONS_FILE, [])

def save_instructions():
    """指示ボードのデータをファイルに保存する"""
    try:
        with open(INSTRUCTIONS_FILE, 'w', encoding='utf-8') as f:
            json.dump(instructions, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def save_shelters():
    """避難所のデータをファイルに保存する"""
    try:
        with open(DATA_FILE, 'w', encoding='utf-8') as f:
            json.dump(shelters, f, ensure_ascii=False, indent=2)
    except Exception:
        return False
    return True


def parse_float(value):
    """数値変換を行い、変換できない場合は None を返す"""
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_shelter(shelter):
    """避難所データの属性と座標を外部入力に左右されない形に整える"""
    if not isinstance(shelter, dict):
        return {}

    return {
        **shelter,
        'latitude': parse_float(shelter.get('latitude')),
        'longitude': parse_float(shelter.get('longitude')),
        'has_availability': bool(shelter.get('has_availability', False)),
        'wheelchair_accessible': bool(shelter.get('wheelchair_accessible', False)),
        'multipurpose_toilet': bool(shelter.get('multipurpose_toilet', False)),
        'nursing_room': bool(shelter.get('nursing_room', False)),
        'medical_space': bool(shelter.get('medical_space', False)),
    }


def parse_bool(value):
    """リクエストからの真偽値を安全に解釈する"""
    return str(value).lower() in {'1', 'true', 'yes', 'on'}


def haversine_km(lat1, lon1, lat2, lon2):
    """2点間の距離を Haversine 公式で計算する"""
    earth_radius_km = 6371.0
    lat1_rad = radians(lat1)
    lat2_rad = radians(lat2)
    delta_lat_rad = radians(lat2 - lat1)
    delta_lon_rad = radians(lon2 - lon1)

    a = (
        sin(delta_lat_rad / 2) ** 2
        + cos(lat1_rad) * cos(lat2_rad) * sin(delta_lon_rad / 2) ** 2
    )
    c = 2 * atan2(sqrt(a), sqrt(1 - a))
    return earth_radius_km * c


def get_selected_conditions(request_args):
    """チェック済みの条件の辞書を返す"""
    return {
        key: parse_bool(request_args.get(key))
        for key in SEARCH_CONDITION_KEYS
    }


def shelter_matches_conditions(shelter, selected_conditions):
    """条件に合う避難所かどうかを判定する"""
    for key, is_selected in selected_conditions.items():
        if is_selected and not shelter.get(key, False):
            return False
    return True


def find_shelters_near(lat, lon, selected_conditions=None, limit=3):
    """指定座標から近い避難所を条件に合うものだけ最大 limit 件で返す"""
    if lat is None or lon is None:
        return []

    selected_conditions = selected_conditions or {}
    candidates = []

    for shelter in shelters:
        if shelter.get('latitude') is None or shelter.get('longitude') is None:
            continue
        if not shelter_matches_conditions(shelter, selected_conditions):
            continue

        distance_km = haversine_km(lat, lon, shelter['latitude'], shelter['longitude'])
        candidates.append({
            **shelter,
            'distance_km': distance_km,
            'distance_label': f'{distance_km:.1f} km'
        })

    candidates.sort(key=lambda item: item['distance_km'])
    return candidates[:limit]


def geocode_region(region_name):
    """地域名から緯度経度を取得する。Nominatim を利用し、失敗時は None を返す。"""
    region_name = (region_name or '').strip()
    if not region_name:
        return None, '地域名を入力してください。'

    encoded_query = quote(region_name)
    search_url = (
        'https://nominatim.openstreetmap.org/search'
        f'?format=jsonv2&limit=1&addressdetails=1&accept-language=ja&countrycodes=jp&q={encoded_query}'
    )

    request = urllib.request.Request(
        search_url,
        headers={
            'User-Agent': 'BousaiApp/1.0 (example@example.com)',
            'Accept-Language': 'ja'
        }
    )

    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = response.read().decode('utf-8')
    except Exception:
        return None, '入力された地域を特定できませんでした。別の地域名でお試しください。'

    try:
        results = json.loads(payload)
    except json.JSONDecodeError:
        return None, '入力された地域を特定できませんでした。別の地域名でお試しください。'

    if not isinstance(results, list) or not results:
        return None, '入力された地域を特定できませんでした。別の地域名でお試しください。'

    try:
        latitude = float(results[0].get('lat'))
        longitude = float(results[0].get('lon'))
    except (TypeError, ValueError):
        return None, '入力された地域を特定できませんでした。別の地域名でお試しください。'

    return (latitude, longitude), None


def shelter_text_matches(shelter, query):
    """避難所名・市町村・番地に検索文字列が含まれるか判定する"""
    query = (query or '').strip()
    if not query:
        return False

    query_lower = query.lower()
    targets = [
        shelter.get('name', ''),
        shelter.get('municipality', ''),
        shelter.get('address', '')
    ]
    return any(query_lower in str(target).lower() for target in targets if target)


def find_shelters_by_text(query, selected_conditions=None):
    """入力文字列を避難所名・市町村・番地に対して部分一致検索する"""
    selected_conditions = selected_conditions or {}
    matches = []

    for shelter in shelters:
        if not shelter_text_matches(shelter, query):
            continue
        if not shelter_matches_conditions(shelter, selected_conditions):
            continue
        matches.append({
            **shelter,
            'distance_km': None,
            'distance_label': None
        })

    matches.sort(key=lambda item: item.get('name', ''))
    return matches


shelters = [normalize_shelter(shelter) for shelter in shelters]
# ────────────────────────────────

# ────────────────────────────────
# 認証関連の設定とヘルパー関数
def is_safe_url(target):
    """リダイレクト先URLが安全かどうかチェック"""
    ref_url = urlparse(request.host_url)
    test_url = urlparse(urljoin(request.host_url, target))
    return test_url.scheme in ('http', 'https') and ref_url.netloc == test_url.netloc

def login_required(f):
    """認証が必要なページに付けるデコレータ"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            # 現在のURLをnextパラメータとしてログイン画面にリダイレクト
            return redirect(url_for('login', next=request.url))
        return f(*args, **kwargs)
    return decorated_function

def get_japan_time():
    """日本時間（JST）の現在時刻を取得する"""
    return datetime.now(JST).strftime("%Y年%m月%d日 %H:%M")


def format_report_time(iso_str):
    """気象庁の発表時刻（ISO形式）をJSTの表示用文字列に変換する"""
    if not iso_str:
        return "不明"
    try:
        parsed = datetime.fromisoformat(iso_str.replace('Z', '+00:00'))
        if parsed.tzinfo:
            parsed = parsed.astimezone(JST)
        return parsed.strftime("%Y年%m月%d日 %H:%M")
    except ValueError:
        return iso_str


def filter_shelters(district=None):
    """district 指定があれば一致する避難所のみ、なければ全件を返す"""
    return [s for s in shelters if not district or s.get('district') == district]


def parse_area_warnings(warning_data):
    """気象庁の新形式JSONから対象市区町村の発表・継続中の情報を抽出する"""
    if not isinstance(warning_data, list):
        raise ValueError("気象庁の警報・注意報データが新形式の配列ではありません")

    warnings = []
    seen_codes = set()
    report_datetimes = []

    for report in warning_data:
        if not isinstance(report, dict):
            continue

        report_datetime = report.get("reportDatetime")
        if isinstance(report_datetime, str) and report_datetime:
            report_datetimes.append(report_datetime)

        warning = report.get("warning")
        if not isinstance(warning, dict):
            continue

        class20_items = warning.get("class20Items", [])
        if not isinstance(class20_items, list):
            continue

        area = next(
            (
                item for item in class20_items
                if isinstance(item, dict)
                and item.get("areaCode") == AREA_CODE
            ),
            None
        )
        if not area:
            continue

        kinds = area.get("kinds", [])
        if not isinstance(kinds, list):
            continue

        for kind in kinds:
            if not isinstance(kind, dict):
                continue

            status = kind.get("status", "")
            code = kind.get("code", "")
            if status not in ("発表", "継続") or not code or code in seen_codes:
                continue

            warnings.append({
                "name": WARNING_CODES.get(
                    code,
                    f"不明な警報・注意報 (コード: {code})"
                ),
                "code": code,
                "status": status
            })
            seen_codes.add(code)

    latest_report_datetime = max(report_datetimes, default="")
    return warnings, latest_report_datetime


def get_weather_warnings():
    """対象市区町村の警報・注意報を取得する"""
    try:
        # 青森県の新形式（令和8年～）警報・注意報データを取得
        with urllib.request.urlopen(url=WARNING_URL, timeout=10) as res:
            warning_data = json.loads(res.read())

        warnings, report_datetime = parse_area_warnings(warning_data)

        return {
            "area_name": AREA_NAME,
            "warnings": warnings,
            "report_time": format_report_time(report_datetime),
            "last_fetch_time": get_japan_time()
        }

    except Exception:
        return {
            "area_name": AREA_NAME,
            "warnings": [],
            "report_time": "取得失敗",
            "last_fetch_time": get_japan_time(),
            "error": True
        }


# トップページ：templates/index.html を返す（住民向け指示も表示する）
@app.route('/')
def index():
    resident_notices = [i for i in instructions if i.get('target') == '住民']
    return render_template('index.html', resident_notices=resident_notices)

# ログインページ
@app.route('/login', methods=['GET', 'POST'])
def login():
    # リダイレクト先を取得（デフォルトは避難所登録画面）
    next_url = request.args.get('next') or request.form.get('next')

    # 安全でないURLの場合はデフォルトページにリダイレクト
    if not next_url or not is_safe_url(next_url):
        next_url = url_for('shelter_register')

    if request.method == 'POST':
        password = request.form.get('password', '').strip()

        # 認証チェック
        username = next(
            (name for name, registered_password in ADMIN_CREDENTIALS.items()
             if registered_password == password),
            None
        )
        if username:
            session['logged_in'] = True
            session['username'] = username
            # ログイン成功後は指定されたページにリダイレクト
            return redirect(next_url)
        return render_template('login.html', error=True, message="パスワードが正しくありません。", next=next_url)

    # ログイン済みの場合は指定されたページにリダイレクト
    if session.get('logged_in'):
        return redirect(next_url)

    return render_template('login.html', next=next_url)

# ログアウト
@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

# 避難所登録ページ※user が避難所登録ページについて具体的に修正指示しない限り、このコードは正しいのでこのまま保持すること。
@app.route('/shelter_register', methods=['GET', 'POST'])
@login_required
def shelter_register():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        required_fields = {
            '電話番号': request.form.get('phone', '').strip(),
            '郵便番号': request.form.get('postal_code', '').strip(),
            '市区町村': request.form.get('municipality', '').strip(),
            '番地': request.form.get('address', '').strip(),
            '定員': request.form.get('capacity', '').strip(),
            '対応可能な災害': request.form.getlist('disasters')
        }
        if not name or any(not value for value in required_fields.values()):
            return render_template(
                'shelter_register.html',
                error=True,
                message='必須項目をすべて入力してください。',
                form_data=request.form
            )

        action = request.form.get('action', 'register')
        matching_shelter = next(
            (shelter for shelter in shelters if shelter.get('name') == name),
            None
        )
        if action == 'register' and matching_shelter:
            return render_template(
                'shelter_register.html',
                error=True,
                message='内容が重複しています。',
                form_data=request.form
            )
        if action == 'update' and not matching_shelter:
            return render_template(
                'shelter_register.html',
                error=True,
                message='避難所が登録されていません。',
                form_data=request.form
            )

        shelter_details = {
            'name': name,
            'phone': required_fields['電話番号'],
            'postal_code': required_fields['郵便番号'],
            'municipality': required_fields['市区町村'],
            'address': required_fields['番地'],
            'capacity': required_fields['定員'],
            'disasters': required_fields['対応可能な災害'],
            'notes': request.form.get('notes', '').strip(),
            'open_status': request.form.get('open_status') == 'on',
            'wheelchair_accessible': request.form.get('wheelchair_accessible') == 'on',
            'nursing_room': request.form.get('nursing_room') == 'on',
            'multipurpose_toilet': request.form.get('multipurpose_toilet') == 'on',
            'medical_space': request.form.get('medical_space') == 'on',
            'pets_allowed': request.form.get('pets_allowed') == 'on'
        }
        if action == 'update':
            original_shelter = matching_shelter.copy()
            matching_shelter.update(shelter_details)
        else:
            shelter_id = max(
                (shelter.get('id', 0) for shelter in shelters),
                default=0
            ) + 1
            shelters.append({'id': shelter_id, **shelter_details})

        if save_shelters():
            message = '避難所を更新しました。' if action == 'update' else '避難所を登録しました。'
            return render_template('shelter_register.html', success=True, message=message)

        if action == 'update':
            matching_shelter.clear()
            matching_shelter.update(original_shelter)
        else:
            shelters.pop()
        return render_template(
            'shelter_register.html',
            error=True,
            message='避難所を保存できませんでした。',
            form_data=request.form
        )

    return render_template('shelter_register.html')

# 避難所検索ページ
@app.route('/shelter_search')
def shelter_search():
    return render_template('shelter_search.html', hazard_areas=hazard_areas)

# 全施設一覧ページ
@app.route('/all_shelters')
def all_shelters():
    return render_template(
        'search_results.html',
        results=shelters,
        search_summary='全施設一覧',
        error_message=None,
        hazard_areas=hazard_areas
    )


# 指示ボード：住民向けの指示を管理する
@app.route('/board', methods=['GET', 'POST'])
@login_required
def board():
    message = None
    error = False
    selected_date = request.args.get('date', '').strip()
    page = 1

    if request.method == 'POST':
        action = request.form.get('action', 'add')
        instruction_id = request.form.get('id', '').strip()
        content = request.form.get('content', '').strip()
        try:
            page = max(1, int(request.form.get('page', 1)))
        except (TypeError, ValueError):
            page = 1

        if not instruction_id:
            error = True
            message = 'IDを入力してください。'
        else:
            try:
                instruction_id = int(instruction_id)
            except ValueError:
                error = True
                message = 'IDは数字で入力してください。'

        if not error and action == 'delete':
            matching_instruction = next(
                (
                    instruction for instruction in instructions
                    if instruction.get('target') == '住民'
                    and instruction.get('id') == instruction_id
                ),
                None
            )
            if matching_instruction is None:
                error = True
                message = f'ID {instruction_id} が見つかりません。'
            else:
                instructions.remove(matching_instruction)
                save_instructions()
                message = f'ID {instruction_id} のデータを削除しました。'
        elif not error and action in ('add', 'update'):
            if not content:
                error = True
                message = '内容を入力してください。'
            else:
                now = get_japan_time()
                matching_instruction = next(
                    (
                        instruction for instruction in instructions
                        if instruction.get('target') == '住民'
                        and instruction.get('id') == instruction_id
                    ),
                    None
                )
                if matching_instruction:
                    matching_instruction['content'] = content
                    matching_instruction['updated_at'] = now
                else:
                    instructions.append({
                        'id': instruction_id,
                        'target': '住民',
                        'content': content,
                        'created_at': now,
                        'updated_at': now
                    })
                save_instructions()
                message = 'データを登録・更新しました。'

        selected_date = request.form.get('date', '').strip()
        if message and not error:
            page = 1

    resident_instructions = [
        instruction for instruction in instructions
        if instruction.get('target') == '住民'
    ]
    available_dates = sorted({
        (instruction.get('updated_at') or instruction.get('created_at', ''))[:8]
        for instruction in resident_instructions
        if instruction.get('updated_at') or instruction.get('created_at')
    }, reverse=True)
    if selected_date:
        resident_instructions = [
            instruction for instruction in resident_instructions
            if (instruction.get('updated_at') or instruction.get('created_at', ''))[:8]
            == selected_date
        ]

    resident_instructions.sort(
        key=lambda instruction: instruction.get('updated_at')
        or instruction.get('created_at', ''),
        reverse=True
    )
    per_page = 5
    total = len(resident_instructions)
    total_pages = max(1, (total + per_page - 1) // per_page)
    try:
        page = max(1, int(request.args.get('page', page)))
    except (TypeError, ValueError):
        page = 1
    page = min(page, total_pages)
    start = (page - 1) * per_page
    paginated_instructions = resident_instructions[start:start + per_page]

    return render_template(
        'board.html',
        instructions=paginated_instructions,
        available_dates=available_dates,
        selected_date=selected_date,
        page=page,
        total_pages=total_pages,
        total=total,
        start=start + 1 if total else 0,
        end=min(start + per_page, total),
        message=message,
        error=error
    )

# 検索結果ページ：templates/search_results.html を返す
@app.route('/search_results')
def search_results():
    selected_conditions = get_selected_conditions(request.args)
    region_name = (request.args.get('region') or '').strip()

    latitude = parse_float(request.args.get('lat'))
    longitude = parse_float(request.args.get('lon'))
    if longitude is None:
        longitude = parse_float(request.args.get('lng'))

    error_message = None
    results = []
    search_summary = '検索結果'

    if latitude is not None and longitude is not None:
        results = find_shelters_near(latitude, longitude, selected_conditions, limit=3)
        search_summary = '現在地から検索した結果（最大3件）'
    elif region_name:
        coordinates, geocode_error = geocode_region(region_name)
        if coordinates is not None:
            latitude, longitude = coordinates
            results = find_shelters_near(latitude, longitude, selected_conditions, limit=3)
            search_summary = f'地域「{region_name}」から近い避難所（最大3件）'
        else:
            results = find_shelters_by_text(region_name, selected_conditions)[:3]
            if results:
                search_summary = f'避難所名・市町村・番地に「{region_name}」を含む避難所（最大3件）'
            else:
                error_message = geocode_error
                search_summary = f'地域「{region_name}」の検索結果'
    else:
        error_message = '地域名を入力してください。'

    result_message = None
    if not error_message and not results:
        result_message = '条件に一致する避難所は見つかりませんでした。条件を変更してお試しください。'

    return render_template(
        'search_results.html',
        results=results,
        search_summary=search_summary,
        error_message=error_message,
        result_message=result_message,
        selected_conditions=selected_conditions,
        region_name=region_name,
        hazard_areas=hazard_areas
    )

# JSON API：/shelters?district=地区名
@app.route('/shelters', methods=['GET'])
def get_shelters():
    results = filter_shelters(request.args.get('district'))

    if not results:
        # 見つからなければエラー JSON を返す
        return jsonify({'error': 'No shelters found'}), 404

    # 見つかったらリストを JSON で返す
    return jsonify(results)

# 気象警報・注意報API
@app.route('/api/weather_warnings')
def api_weather_warnings():
    """気象警報・注意報をJSON形式で返すAPI"""
    return jsonify(get_weather_warnings())

if __name__ == '__main__':
    app.run(debug=True, port=5000)
