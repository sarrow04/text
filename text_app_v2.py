# テキスト分析アプリ v2（Streamlit）  2026-12-24
# 変更履歴
#   v2: 「❓ 使い方」を追加（押したときだけ出る）
#   v1: 新規作成。文章の確認／よく出る言葉／文を探す／言葉のつながり／グループの特徴／ルールで分類／良い・悪い／話題に分ける／似た文章／移り変わり／自動分類
import html
import io
import os
import re
import unicodedata

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st
from pandas.api import types as pt

# ==================== 設定（ここだけ変える） ====================
# 【タイトル】何の設定か: 画面の一番上とブラウザのタブに出る名前
#   入れ方: 文字列  例: 'データ探偵事務所 証言分析室'   空のとき: タイトルが空欄になる（動作には影響なし）
APP_TITLE = 'テキスト分析アプリ'
# 【集計しない言葉】何の設定か: どんな文章にも出るので、集計から外す言葉の初期値（画面でも変えられる）
#   入れ方: カンマ区切りの文字列  例: '思う, 感じる, 特に'   空のとき: 何も外さない
STOPWORDS = '思う, 感じる, 為る, 居る, 有る, 成る, 言う, 事, 物, 時, 所, 方, 様, 訳, 特に, 本当, とても, 良く, なし, 無し'
# 【行の上限】何の設定か: 一度に分析する行の数。多いと時間がかかる
#   入れ方: 整数  例: 20000   空は不可（20000に戻す）
MAX_ROWS = 20000
# 【種類数の上限】何の設定か: 値の種類がこの数以下の列を「カテゴリ列」として選択肢に出す
#   入れ方: 整数  例: 50   空は不可（50に戻す）
MAX_CATS = 50
# 【乱数の種】何の設定か: 図の配置や学習で毎回同じ結果にするための番号
#   入れ方: 整数  例: 42   空は不可（42に戻す）
SEED = 42
# ================================================================

BLUE, ORANGE = '#2F6FB5', '#D9822B'
st.set_page_config(page_title=APP_TITLE or 'app', page_icon='📝', layout='wide', initial_sidebar_state='collapsed')
S = st.session_state


# ---------- 共通の道具 ----------
def read_table(raw, name):
    """CSV / Excel を読む。CSVは文字コードを順に試す"""
    if name.lower().endswith(('.xlsx', '.xls')):
        return pd.read_excel(io.BytesIO(raw))
    for enc in ('utf-8-sig', 'cp932'):
        try:
            return pd.read_csv(io.BytesIO(raw), encoding=enc)
        except UnicodeDecodeError:
            continue
    raise ValueError('文字コードを判定できません。UTF-8 か Shift-JIS で保存し直してください')


def to_date(s):
    return s if pt.is_datetime64_any_dtype(s) else pd.to_datetime(s.astype('string'), errors='coerce', format='mixed')


def is_date_like(s):
    if pt.is_datetime64_any_dtype(s):
        return True
    if pt.is_numeric_dtype(s) or pt.is_bool_dtype(s):
        return False
    x = s.dropna().astype(str).head(200)
    if x.empty or not x.str.contains(r'\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}').mean() > .8:
        return False
    return pd.to_datetime(x, errors='coerce', format='mixed').notna().mean() > .8


def is_id_like(s):
    x = s.dropna()
    if len(x) <= 20 or pt.is_float_dtype(s) or x.nunique() / len(x) <= .95:
        return False
    # 整数の列は、金額や面積かもしれないので、列名が ID らしいときだけ ID とみなす
    return not pt.is_numeric_dtype(s) or bool(re.search(r'(^|[_\s])(id|no|code|key)$|ID$|Id$|番号|コード', str(s.name)))


def cols_of(df):
    """列を 数値・日付・カテゴリ に分ける"""
    date = [c for c in df if is_date_like(df[c])]
    num = [c for c in df if pt.is_numeric_dtype(df[c]) and not pt.is_bool_dtype(df[c]) and c not in date]
    cat = [c for c in df if c not in date and 1 <= df[c].nunique() <= MAX_CATS and (c not in num or df[c].nunique() <= 10)]
    return num, date, cat


def pick(label, options, hints=(), key=None, **kw):
    """列名の手がかりから初期値を選ぶセレクトボックス"""
    options = list(options)
    i = next((j for h in hints for j, o in enumerate(options) if h.lower() in str(o).lower()), 0)
    return st.selectbox(label, options, index=i if options else None, key=key, **kw)


def need(ok, msg):
    if not ok:
        st.info(msg)
        st.stop()


def show(df, **kw):
    st.dataframe(df, width='stretch', **kw)


def chart(c, h=320):
    st.altair_chart(c.properties(height=h).configure_axisY(labelOverlap=False).configure_legend(columns=1, labelLimit=300), width='stretch')


def download(df, name, label='CSVをダウンロード'):
    st.download_button('📥 ' + label, df.to_csv(index=False).encode('utf-8-sig'), name, 'text/csv')


def metrics(items):
    """数字を横に並べる（スマホでも縦に長くならない）"""
    with st.container(horizontal=True):
        for k, v, *delta in items:
            st.metric(k, v, *delta, width='content')


def values_of(s):
    return s.dropna().astype('string').str.strip().value_counts().index.tolist()


def esc(c):
    """列名の . [ ] : を Altair が記号と解釈しないように、描画用の安全な名前の表を作るための接頭辞"""
    return re.sub(r'([.\[\]:\\\'"])', r'\\\1', str(c))


def F(c, kind, **kw):
    return dict(field=esc(c), type=kind, title=str(c), **kw)


def set_df(new, label):
    S.history.append((label, S.df))
    S.history = S.history[-10:]
    S.df = new.reset_index(drop=True)


def load(df, name):
    df.columns = [str(c).strip() for c in df.columns]
    S.df, S.name, S.history = df, name, []


def sample_data():
    """架空のお店アンケート。店舗と満足度によって出やすい言葉を変えてある"""
    r = np.random.default_rng(7)
    good = ['スタッフの対応が丁寧で良かったです。', '料理がとても美味しかった。', '店内が清潔で過ごしやすい。', '注文してから料理が来るまで早かった。', '駅から近くて便利です。', '子ども連れでも入りやすくて嬉しい。', 'ランチの値段が安くて満足。', '店員さんが笑顔で気持ちよかった。']
    bad = ['料理が出てくるまで時間がかかりすぎる。', '店員の態度が悪くて残念でした。', '値段が高いわりに量が少ない。', '隣の席が近くて狭いと感じた。', '予約したのに待たされた。', 'トイレが汚いので改善してほしい。', '味が薄くて美味しくない。', '会計のときに長く並んだ。']
    mid = ['駐車場がもう少し広いと助かります。', 'メニューの種類を増やしてほしい。', '普通に利用できました。', 'また機会があれば行きます。', '予約がアプリでできると便利だと思う。']
    rows = []
    for k in range(500):
        shop = r.choice(['駅前店', '公園通り店', '本町店'])
        p = {'駅前店': .45, '公園通り店': .7, '本町店': .55}[shop]
        s = int(np.clip(round(r.normal(1.8 + 2.9 * p, .9)), 1, 5))
        g = np.ones(8)
        b = np.ones(8)
        g[4] = 4 if shop == '駅前店' else .3
        g[5] = 4 if shop == '公園通り店' else .7
        b[[0, 4]] = 5 if shop == '駅前店' else 1
        n = r.integers(1, 4)
        t = [r.choice(good, p=g / g.sum()) if r.random() < (s - 1) / 4 else r.choice(bad, p=b / b.sum()) if r.random() < .75 else r.choice(mid) for _ in range(n)]
        rows.append((f'R{k:04}', (pd.Timestamp('2026-04-01') + pd.Timedelta(days=int(r.integers(0, 240)))).strftime('%Y-%m-%d'), shop, r.choice(['20代', '30代', '40代', '50代以上']), s, ''.join(dict.fromkeys(t))))
    d = pd.DataFrame(rows, columns=['回答ID', '回答日', '店舗', '年代', '満足度', '自由回答'])
    d.loc[r.random(500) < .04, '自由回答'] = None
    d.loc[r.random(500) < .02, '自由回答'] = '特になし'
    return d


# ---------- 言葉に分ける ----------
@st.cache_resource(show_spinner=False)
def tokenizer():
    from sudachipy import dictionary
    d = dictionary.Dictionary()
    return d.tokenizer() if hasattr(d, 'tokenizer') else d.create()


NEG = {'無い', 'ない', 'ぬ', 'ず', 'まい'}   # 打ち消しの言葉


def same(d):
    return d


def split_text(text, words):
    """1つの文章 → [(そろえた語, 品詞, 細かい品詞, 文の番号), …]。words は分けずに1語として扱う言葉"""
    from sudachipy import tokenizer as tk
    T, C = tokenizer(), tk.Tokenizer.SplitMode.C
    out = []
    text = re.sub(r'https?://\S+', ' ', unicodedata.normalize('NFKC', text))
    for n, sent in enumerate(x for x in re.split(r'(?<=[。！？!?\n])', text) if x.strip()):
        parts = re.split('(' + '|'.join(map(re.escape, sorted(words, key=len, reverse=True))) + ')', sent) if words else [sent]
        prev = ''
        for p in parts:
            if p in words:
                out.append((p, '名詞', '指定語', n))
                continue
            for a in range(0, len(p), 5000):   # とても長い文は、読み込める長さに区切る
                for m in T.tokenize(p[a:a + 5000], C):
                    q = m.part_of_speech()
                    suf = {'易い': 'やすい', '難い': 'にくい', '辛い': 'づらい'}.get(m.normalized_form())
                    if suf and q[0] == '接尾辞' and prev:   # 「使い＋やすい」は「使いやすい」という1語にする
                        out[-1] = (prev + suf, '形容詞', '一般', n)
                        prev = ''
                        continue
                    prev = m.surface() if q[0] == '動詞' else ''
                    if q[0] not in ('空白', '補助記号'):
                        out.append((m.normalized_form(), q[0], q[1], n))
    return out


@st.cache_data(show_spinner='文章を言葉に分けています…（件数が多いと時間がかかります）', max_entries=4)
def split_all(texts, words):
    u = {t: split_text(t, words) for t in set(texts)}
    return [u[t] for t in texts]


POS = {'名詞': '名詞', '動詞': '動詞', '形容詞': '形容詞・形状詞', '形状詞': '形容詞・形状詞', '副詞': '副詞', '感動詞': '感動詞'}


def keep(tok, kinds, stop):
    w, p, q, _ = tok
    if POS.get(p) not in kinds or w in stop or w in NEG:
        return False
    if q in ('数詞', '代名詞') or (q == '非自立可能' and p in ('名詞', '動詞')):
        return False
    return not re.fullmatch(r'[\d\W_]+|[ぁ-ん]|[a-zA-Z]', w)


def rule_lines(text):
    """「名前: 言葉, 言葉」の行を読む"""
    out = []
    for ln in text.splitlines():
        if re.search('[:：]', ln):
            k, v = re.split('[:：]', ln, maxsplit=1)
            v = [w.strip() for w in re.split('[,、]', v) if w.strip()]
            if k.strip() and v:
                out.append((k.strip(), v))
    return out


def words_of(text):
    return [w.strip() for w in re.split(r'[,、\n]', text) if w.strip()]


def norm_word(w):
    """入力した言葉を、集計に使う形にそろえる（例: 美味しかった → 美味しい）"""
    t = [x for x in split_text(w, ()) if x[1] not in ('助詞', '助動詞')]
    return t[0][0] if len(t) == 1 else unicodedata.normalize('NFKC', w)


def doc_table(docs):
    """文章ごとの語の有無（文章×語の表）"""
    from sklearn.feature_extraction.text import CountVectorizer
    cv = CountVectorizer(analyzer=same, binary=True)
    X = cv.fit_transform(docs)
    return X.tocsc(), np.array(cv.get_feature_names_out())


def tfidf(docs, min_df=2):
    from sklearn.feature_extraction.text import TfidfVectorizer
    v = TfidfVectorizer(analyzer=same, min_df=min_df, sublinear_tf=True)
    try:
        return v, v.fit_transform(docs)
    except ValueError:
        need(False, '共通する言葉が少なすぎて計算できません。「言葉の設定」を見直すか、文章を増やしてください')


def add_cols(df, new, label):
    if st.button('今の表に列を追加する', type='primary', key=f'add:{label}'):
        set_df(df.drop(columns=[c for c in new if c in df]).join(new), label)
        S.msg = f'{len(new.columns)}列を追加しました: {"、".join(new.columns)}'
        st.rerun()


def bars(t, y, x, color=BLUE):
    chart(alt.Chart(t).mark_bar(color=color).encode(x=alt.X(**F(x, 'quantitative')), y=alt.Y(**F(y, 'nominal', sort=None)), tooltip=[alt.Tooltip(**F(c, 'nominal')) for c in t]), max(140, 24 * len(t) + 40))


def groups(df, key, label='グループの列'):
    cat = [c for c in cols_of(df)[2] if c != TEXT and df[c].nunique() > 1]
    need(cat, 'グループに使える列（店舗・年代など）がありません')
    return pick(label, cat, ['店舗', '満足', '評価', '年代', 'カテゴリ'], key=key)


# ---------- 1. 文章の確認 ----------
def page_check(df, text, toks, docs):
    n = text.str.len()
    has = text.ne('')
    dup = text[has].duplicated(keep=False)
    metrics([('文章あり', f'{int(has.sum()):,}'), ('空欄', f'{int((~has).sum()):,}'), ('文字数（中央値）', f'{n[has].median():,.0f}'), ('同じ文章がある行', f'{int(dup.sum()):,}')])
    h, e = np.histogram(n[has], bins=min(30, max(5, int(n[has].nunique()))))
    chart(alt.Chart(pd.DataFrame({'a': e[:-1], 'b': e[1:], '件数': h})).mark_bar(color=BLUE).encode(x=alt.X('a:Q', title='文字数'), x2='b:Q', y='件数:Q'), 220)
    v = text[has].value_counts()
    if (v > 1).any():
        st.write('**同じ文章**（定型文やコピーの可能性）')
        show(v[v > 1].head(30).rename_axis('文章').reset_index(name='件数'), hide_index=True)
    pat = {'メールアドレス': r'[\w.+-]+@[\w-]+\.[\w.]+', '電話番号': r'(?<!\d)0\d{1,4}[-ー(\s]?\d{1,4}[-ー)\s]?\d{3,4}(?!\d)', '郵便番号': r'〒\s*\d{3}'}
    k = {a: text.str.contains(b, regex=True) for a, b in pat.items()}
    hit_ = {a: int(b.sum()) for a, b in k.items() if b.any()}
    if hit_:
        st.warning('個人情報らしい文字があります: ' + '、'.join(f'{a} {b:,}件' for a, b in hit_.items()))
        show(df[np.logical_or.reduce([b for b in k.values()])].head(50))
    else:
        st.caption('メールアドレス・電話番号・郵便番号らしい文字は見つかりませんでした。名前や住所は自動では調べられません。')
    st.write('**長い順の文章**')
    show(df.assign(文字数=n).sort_values('文字数', ascending=False).head(50), hide_index=True)


# ---------- 2. よく出る言葉 ----------
def page_freq(df, text, toks, docs):
    from collections import Counter
    n = st.slider('表示する数', 10, 60, 25, 5)
    c, d = Counter(w for x in docs for w in x), Counter(w for x in docs for w in set(x))
    N = sum(1 for x in docs if x)
    t = pd.DataFrame([(w, d[w], round(d[w] / N * 100, 1), c[w]) for w in d], columns=['言葉', '出てくる文章の数', '割合(%)', '出てくる回数']).sort_values(['出てくる文章の数', '出てくる回数'], ascending=False)
    a, b = st.tabs(['グラフ', 'ワードクラウド'])
    with a:
        bars(t.head(n), '言葉', '出てくる文章の数')
    with b:
        import matplotlib_fontja
        from wordcloud import WordCloud
        font = os.path.join(os.path.dirname(matplotlib_fontja.__file__), 'fonts', 'ipaexg.ttf')
        cols = ['#2F6FB5', '#174A7E', '#5B8DB8', '#D9822B', '#4B5563']
        wc = WordCloud(font_path=font, width=1000, height=560, background_color='white', max_words=n * 3, random_state=SEED, color_func=lambda word, **k: cols[sum(map(ord, word)) % 5])
        st.image(wc.generate_from_frequencies(dict(zip(t['言葉'], t['出てくる文章の数']))).to_array(), width='stretch')
        st.caption('大きいほど多くの文章に出てくる言葉です。色に意味はありません。')
    show(t.head(500), hide_index=True)
    download(t, 'words.csv')


# ---------- 3. 前後の文を読む ----------
def page_find(df, text, toks, docs):
    q = st.text_input('探す言葉（カンマ区切りで複数）', placeholder='例: 予約, 待つ')
    how = st.radio('条件', ['どれかを含む', 'すべて含む'], horizontal=True)
    ws = words_of(q)
    need(ws, '探す言葉を入れてください')
    nt = text.map(lambda x: unicodedata.normalize('NFKC', x).lower())
    m = []
    for w in ws:
        k = norm_word(w)   # 「美味しい」で探して「美味しかった」も見つかるように、そろえた語でも調べる
        m.append(nt.str.contains(unicodedata.normalize('NFKC', w).lower(), regex=False).to_numpy() | np.array([any(x[0] == k for x in t) for t in toks], bool))
    ok = np.logical_or.reduce(m) if how.startswith('どれ') else np.logical_and.reduce(m)
    st.write(f'**{int(ok.sum()):,}件**（文章のある行の {ok.sum() / max(1, text.ne("").sum()):.1%}）')
    need(ok.any(), '見つかりませんでした')
    d = df[ok]
    with st.container(border=True, height=420):
        for x in text[ok].head(100):
            y = html.escape(x)
            for w in ws:
                y = re.sub(re.escape(html.escape(w)), lambda z: f'<mark>{z.group()}</mark>', y, flags=re.I)
            st.markdown(f'<div style="padding:6px 0;border-bottom:1px solid #8884">{y}</div>', unsafe_allow_html=True)
    if ok.sum() > 100:
        st.caption('最初の100件を表示しています。')
    cat = [c for c in cols_of(df)[2] if c != TEXT and df[c].nunique() > 1]
    if cat:
        g = st.selectbox('この言葉が出る割合を比べる列', cat)
        z = pd.DataFrame({'g': df[g].astype('string'), 'h': ok})[text.ne('')].dropna().groupby('g')['h'].agg(['size', 'sum']).set_axis(['件数', '該当数'], axis=1).rename_axis(g).reset_index()
        z['割合(%)'] = (z['該当数'] / z['件数'] * 100).round(1)
        show(z, hide_index=True)
    download(d, 'found.csv', '該当する行をCSVで保存')


# ---------- 4. つながり（共起ネットワーク） ----------
def page_net(df, text, toks, docs):
    import networkx as nx
    st.caption('同じ文によく一緒に出てくる言葉を線でつなぎます。')
    a, b = st.columns(2)
    nw = a.slider('言葉の数', 10, 80, 35, 5)
    ne = b.slider('線の数', 10, 120, 45, 5)
    kinds, stop = S.kinds, S.stopset
    sent = []
    for t in toks:
        g = {}
        for x in t:
            if keep(x, kinds, stop):
                g.setdefault(x[3], set()).add(SYN.get(x[0], x[0]))
        sent += list(g.values())
    X, W = doc_table(sent)
    n = np.asarray(X.sum(0)).ravel()
    top = np.argsort(-n)[:nw]
    top = top[n[top] >= 3]
    need(len(top) > 2, '3回以上出てくる言葉が足りません')
    C = (X[:, top].T @ X[:, top]).toarray()
    k = n[top]
    E = [(i, j, C[i, j] / (k[i] + k[j] - C[i, j]), C[i, j]) for i in range(len(top)) for j in range(i) if C[i, j] >= 2]
    E = sorted(E, key=lambda e: -e[2])[:ne]
    need(E, '一緒に出てくる言葉の組み合わせがありません')
    G = nx.Graph()
    G.add_weighted_edges_from([(W[top[i]], W[top[j]], float(w)) for i, j, w, _ in E])
    H = nx.complete_graph(list(G))   # つながっていない言葉が遠くへ離れすぎないように、全部をごく弱くつないで配置を決める
    nx.set_edge_attributes(H, .03, 'weight')
    H.add_weighted_edges_from([(p, q, .3 + d['weight']) for p, q, d in G.edges(data=True)])
    P = nx.spring_layout(H, seed=SEED, k=3 / np.sqrt(len(G)), iterations=200)
    Q = np.array([P[w] for w in G])
    wide = np.array([.055 * len(w) + .03 for w in G])
    for _ in range(400):   # 文字が重なる組を少しずつ離す
        dx, dy = Q[:, None, 0] - Q[None, :, 0], Q[:, None, 1] - Q[None, :, 1]
        ox, oy = wide[:, None] + wide[None, :] - np.abs(dx), .13 - np.abs(dy)
        hit_ = (ox > 0) & (oy > 0) & ~np.eye(len(Q), dtype=bool)
        if not hit_.any():
            break
        side = np.where(np.triu(np.ones_like(dx), 1) > 0, 1, -1)
        useY = oy < ox
        Q[:, 0] += (np.where(hit_ & ~useY, ox / 4 * np.where(dx == 0, side, np.sign(dx)), 0)).sum(1).clip(-.1, .1)
        Q[:, 1] += (np.where(hit_ & useY, oy / 4 * np.where(dy == 0, side, np.sign(dy)), 0)).sum(1).clip(-.1, .1)
    P = dict(zip(G, Q))
    grp = {w: i for i, s in enumerate(nx.community.greedy_modularity_communities(G, weight='weight')) for w in s}
    size = dict(zip(W[top], k))
    N = pd.DataFrame([{'言葉': w, 'x': p[0], 'y': p[1], '文の数': int(size[w]), 'g': str(min(grp[w], 7))} for w, p in P.items()])
    L = pd.DataFrame([{'x': P[a][0], 'y': P[a][1], 'x2': P[b][0], 'y2': P[b][1], 'w': d['weight']} for a, b, d in G.edges(data=True)])
    ax = dict(axis=None, scale=alt.Scale(domain=[float(Q[:, 0].min() - .2), float(Q[:, 0].max() + .2)]))
    ay = dict(axis=None, scale=alt.Scale(domain=[float(Q[:, 1].min() - .1), float(Q[:, 1].max() + .1)]))
    base = alt.Chart(N).encode(x=alt.X('x:Q', **ax), y=alt.Y('y:Q', **ay))
    chart((alt.Chart(L).mark_rule(color='#9CA3AF').encode(x=alt.X('x:Q', **ax), y=alt.Y('y:Q', **ay), x2='x2:Q', y2='y2:Q', size=alt.Size('w:Q', scale=alt.Scale(range=[1, 5]), legend=None))
           + base.mark_circle(opacity=.85).encode(size=alt.Size('文の数:Q', scale=alt.Scale(range=[120, 900]), legend=None),
                                                  color=alt.Color('g:N', scale=alt.Scale(domain=list('01234567'), range=['#9CC3E6', '#F2B880', '#9FD3B0', '#E3A7C4', '#C3B5EA', '#D1B48C', '#8FD3D8', '#C9CDD3']), legend=None), tooltip=['言葉', '文の数'])
           + base.mark_text(fontSize=13, fontWeight='bold', color='#111827', stroke='white', strokeWidth=2.5).encode(text='言葉') + base.mark_text(fontSize=13, fontWeight='bold', color='#111827').encode(text='言葉')).resolve_scale(size='independent'), 560)
    st.caption('円が大きい＝多く出てくる。線が太い＝一緒に出やすい。同じ色＝まとまりが強い言葉。円の位置そのものに意味はありません。')
    t = pd.DataFrame([(W[top[i]], W[top[j]], int(c), round(w, 3)) for i, j, w, c in E], columns=['言葉A', '言葉B', '一緒に出た文の数', 'つながりの強さ'])
    show(t, hide_index=True)
    download(t, 'network.csv')


# ---------- 5. グループの特徴 ----------
def page_group(df, text, toks, docs):
    g = groups(df, 'grp')
    s = df[g].astype('string')
    ok = s.notna().to_numpy() & text.ne('').to_numpy()
    X, W = doc_table(docs)
    X, s = X[ok], s[ok].to_numpy()
    lo = st.slider('何件以上の文章に出る言葉を使うか', 2, 50, 5)
    n = np.asarray(X.sum(0)).ravel()
    use = n >= lo
    need(use.any(), '条件に合う言葉がありません。数を小さくしてください')
    X, W, n = X[:, use], W[use], n[use]
    rows = []
    for v, m in pd.Series(s).value_counts().head(8).items():
        a = s == v
        x = np.asarray(X[a].sum(0)).ravel()
        A, B = a.sum(), (~a).sum()
        if B == 0:
            continue
        y = n - x
        # 出てくる割合の差が、件数の少なさによる偶然ではないかも考えて並べる（z値）
        z = np.log((x + .5) / (A - x + .5)) - np.log((y + .5) / (B - y + .5))
        z = z / np.sqrt(1 / (x + .5) + 1 / (A - x + .5) + 1 / (y + .5) + 1 / (B - y + .5))
        o = [i for i in np.argsort(-z)[:12] if z[i] > 1.64]
        rows += [{g: v, '言葉': W[i], 'このグループ(%)': round(x[i] / A * 100, 1), 'ほか(%)': round(y[i] / B * 100, 1), '特徴の強さ': round(float(z[i]), 2), '件数': int(x[i])} for i in o]
        st.write(f'**{v}**（{A:,}件）')
        if not o:
            st.caption('はっきりした特徴のある言葉はありません。')
            continue
        o2 = [W[i] for i in o]
        d = pd.DataFrame([{'言葉': W[i], '割合(%)': q, '比べる相手': k} for i in o for q, k in ((x[i] / A * 100, 'このグループ'), (y[i] / B * 100, 'ほか'))])
        chart(alt.Chart(d).mark_bar().encode(y=alt.Y('言葉:N', sort=o2, title=None), yOffset='比べる相手:N', x=alt.X('割合(%):Q', title='その言葉が出る文章の割合(%)'),
                                             color=alt.Color('比べる相手:N', scale=alt.Scale(domain=['このグループ', 'ほか'], range=[BLUE, '#C4CAD3']), legend=alt.Legend(orient='top', title=None)), tooltip=['言葉', '比べる相手', alt.Tooltip('割合(%):Q', format='.1f')]), 34 * len(o) + 70)
    if rows:
        t = pd.DataFrame(rows)
        show(t, hide_index=True)
        download(t, 'group_words.csv')
    st.caption('「特徴の強さ」は、ほかのグループより出やすい度合いです。言葉をたくさん比べているので、弱いものには偶然も混ざります。必ず「文を探す」で元の文章を読んで確かめてください。')


# ---------- 6. ルールで分類 ----------
def page_rule(df, text, toks, docs):
    st.caption('1行に「分類名: 言葉, 言葉」と書きます。1つの文章が複数の分類に入ることもあります。')
    ex = '接客: スタッフ, 店員, 対応, 態度\n待ち時間: 待つ, 時間, 遅い, 並ぶ\n料理: 料理, 味, 美味しい, 量\n価格: 値段, 料金, 高い, 安い\n店内: 店内, 席, 狭い, トイレ, 清潔' if S.name.startswith('サンプル') else ''
    rs = rule_lines(st.text_area('ルール', ex, height=170, placeholder='接客: スタッフ, 店員, 対応\n価格: 値段, 料金, 高い, 安い'))
    need(rs, 'ルールを1行以上入れてください')
    nt = text.map(lambda x: unicodedata.normalize('NFKC', x))
    all_ = [{x[0] for x in t} for t in toks]
    H = pd.DataFrame(index=df.index)
    for k, ws in rs:
        nw = {norm_word(w) for w in ws}
        # ひらがな・1文字の言葉は、別の言葉の一部に当たりやすいので、分けた語だけで調べる（例: 「味」が「意味」に当たらない）
        sub = [unicodedata.normalize('NFKC', w) for w in ws if len(w) > 1 and not re.fullmatch('[ぁ-ん]+', w)]
        m = np.array([bool(a & nw) for a in all_])
        for w in sub:
            m |= nt.str.contains(w, regex=False).to_numpy()
        H[k] = m if k not in H else H[k] | m
    has = text.ne('')
    t = pd.DataFrame({'分類': H.columns, '件数': H.sum().to_numpy(), '割合(%)': (H[has].mean() * 100).round(1).to_numpy()}).sort_values('件数', ascending=False)
    no = has & ~H.any(axis=1)
    bars(t, '分類', '割合(%)')
    st.write(f'どれにも入らない文章: **{int(no.sum()):,}件**（{no.sum() / max(1, has.sum()):.1%}）')
    with st.expander('どれにも入らない文章を見る（ルールを足すヒント）'):
        show(text[no].head(200).to_frame('文章'), hide_index=True)
    cat = [c for c in cols_of(df)[2] if c != TEXT and df[c].nunique() > 1]
    if cat:
        g = st.selectbox('分類の割合を比べる列', cat)
        z = (H[has].groupby(df[g][has].astype('string')).mean() * 100).round(1)
        st.write('**分類ごとの割合(%)**')
        show(z.reset_index())
    add_cols(df, H.astype(int).add_prefix('分類_'), 'ルール分類')


# ---------- 7. 良い・悪いの言葉 ----------
GOOD = '良い, 美味しい, 満足, 丁寧, 親切, 清潔, 綺麗, 便利, 嬉しい, 楽しい, 早い, 安い, 笑顔, 快適, 素晴らしい, 最高, 好き, 助かる, 安心, 気持ち良い, 分かりやすい, わかりやすい, 使いやすい, 過ごしやすい, 入りやすい'
BAD = '悪い, 不満, 残念, 汚い, 遅い, 高い, 狭い, 不便, 不快, 最悪, 嫌い, 困る, 雑, 薄い, 少ない, 煩い, 難しい, 不安, 待たされる, 使いづらい, 使いにくい, 分かりにくい, わかりにくい, 失礼, ひどい, 不親切'


def page_senti(df, text, toks, docs):
    st.caption('決めた言葉の数で、良い内容か悪い内容かを大まかに分けます。「美味しくない」のような打ち消しは逆に数えます。')
    with st.expander('言葉の一覧を直す（結果はこの一覧しだいで変わります）'):
        g = {norm_word(w) for w in words_of(st.text_area('良い言葉', GOOD, height=110))}
        b = {norm_word(w) for w in words_of(st.text_area('悪い言葉', BAD, height=110))}
        st.caption('「高い」のように、値段なら悪くても品質なら良い言葉は、内容に合わせて入れるか外すか決めてください。')
    from collections import Counter
    cg, cb, sc = Counter(), Counter(), []
    for t in toks:
        p = n = 0
        for i, x in enumerate(t):
            v = 1 if x[0] in g else -1 if x[0] in b else 0
            if not v:
                continue
            # すぐ後ろ（同じ文の中）に打ち消しがあれば逆にする。「少なくない」など
            nxt = [y for y in t[i + 1:i + 4] if y[3] == x[3]]
            neg = False
            for y in nxt:
                if y[0] in NEG:
                    neg = True
                    break
                if y[1] not in ('助詞', '助動詞'):
                    break
            v = -v if neg else v
            w = x[0] + ('（打ち消し）' if neg else '')
            if v > 0:
                p += 1
                cg[w] += 1
            else:
                n += 1
                cb[w] += 1
        sc.append((p, n))
    P, N = np.array(sc).T if sc else (np.array([]), np.array([]))
    has = text.ne('')
    lab = pd.Series(np.select([~has, P > N, N > P, P + N > 0], ['（空欄）', '良い', '悪い', '半々'], '判定なし'), index=df.index)
    c = lab[has].value_counts().reindex(['良い', '悪い', '半々', '判定なし'], fill_value=0)
    metrics([(k, f'{v / max(1, has.sum()):.1%}') for k, v in c.items()])
    if c['判定なし'] > has.sum() * .4:
        st.warning('一覧の言葉が出てこない文章が多いため、結果は参考程度です。「よく出る言葉」を見て、一覧に足してください。')
    x, y = st.columns(2)
    for q, k, n, h in ((x, cg, '良い言葉', BLUE), (y, cb, '悪い言葉', ORANGE)):
        with q:
            t = pd.DataFrame(k.most_common(12), columns=[n, '回数'])
            if len(t):
                bars(t, n, '回数', h)
    cat = [q for q in cols_of(df)[2] if q != TEXT and df[q].nunique() > 1]
    if cat:
        g_ = st.selectbox('割合を比べる列', cat)
        z = pd.crosstab(df[g_][has].astype('string'), lab[has], normalize='index').mul(100).round(1).reindex(columns=c.index, fill_value=0).rename_axis(g_).reset_index()
        show(z, hide_index=True)
    st.write('**判定の中身**')
    k = st.radio('見る判定', list(c.index), horizontal=True, label_visibility='collapsed')
    show(pd.DataFrame({'文章': text, '良い言葉の数': P, '悪い言葉の数': N})[lab == k].head(200), hide_index=True)
    st.caption('皮肉や、文脈で意味が変わる言葉は正しく判定できません。割合の比較や、読む文章を選ぶ手がかりとして使ってください。')
    add_cols(df, pd.DataFrame({'良い言葉の数': P, '悪い言葉の数': N, '良い悪いの判定': lab}, index=df.index), '良い悪い')


# ---------- 8. 話題に分ける ----------
def page_topic(df, text, toks, docs):
    from sklearn.decomposition import NMF
    k = st.slider('話題の数', 2, 12, 5)
    ok = np.array([len(d) > 0 for d in docs])
    need(ok.sum() >= 20, '言葉のある文章が20件以上必要です')
    D = [d for d, o in zip(docs, ok) if o]
    v, X = tfidf(D, 3 if len(D) >= 100 else 2)
    need(X.shape[1] > k, '共通する言葉が少なすぎて、話題に分けられません')
    m = NMF(k, init='nndsvda', random_state=SEED, max_iter=600)
    W = m.fit_transform(X)
    words = np.array(v.get_feature_names_out())
    top = [words[np.argsort(-h)[:8]] for h in m.components_]
    share = W / np.maximum(W.sum(1, keepdims=True), 1e-12)
    main = np.where(W.sum(1) > 0, W.argmax(1), -1)
    o = np.argsort(-np.bincount(main[main >= 0], minlength=k))
    rank = {t: i + 1 for i, t in enumerate(o)}
    lab = pd.Series('（分類なし）', index=df.index)
    lab.iloc[np.flatnonzero(ok)] = [f'話題{rank[t]}: ' + '・'.join(top[t][:3]) if t >= 0 else '（分類なし）' for t in main]
    T = text[ok].to_numpy()
    for t in o:
        a = main == t
        name = f'話題{rank[t]}: ' + '・'.join(top[t][:3])
        with st.expander(f'{name}（{int(a.sum()):,}件・{a.mean():.0%}）', expanded=rank[t] <= 2):
            st.write('**中心の言葉**: ' + '、'.join(top[t]))
            for x in list(dict.fromkeys(T[np.argsort(-(W[:, t] * share[:, t]))][:50]))[:4]:
                st.markdown(f'<div style="padding:4px 0">・{html.escape(x[:200])}</div>', unsafe_allow_html=True)
    cat = [c for c in cols_of(df)[2] if c != TEXT and df[c].nunique() > 1]
    if cat:
        g = st.selectbox('話題の割合を比べる列', cat)
        z = pd.crosstab(df[g].astype('string'), lab.where(ok), normalize='index').mul(100).round(1).reset_index()
        show(z, hide_index=True)
    st.caption('1つの文章に複数の話題があるときは、一番強い話題に入れています。話題の数を変えて、内容が分かりやすく分かれるところを探してください。')
    add_cols(df, pd.DataFrame({'話題': lab}), '話題')


# ---------- 9. 似た文章 ----------
def page_sim(df, text, toks, docs):
    q = st.text_area('この文章に似たものを探す', placeholder='例: 予約したのに長く待たされた')
    need(q.strip(), '文章を入れてください')
    v, X = tfidf(docs, 1)
    kq = [SYN.get(x[0], x[0]) for x in split_text(q, S.words) if keep(x, S.kinds, S.stopset)]
    y = v.transform([kq])
    need(y.nnz, 'データに出てくる言葉がありません。別の言い方で試してください')
    s = np.asarray((X @ y.T).todense()).ravel()
    i = np.argsort(-s)[:50]
    i = i[s[i] > .05]
    need(len(i), '似た文章が見つかりませんでした')
    st.caption('探すのに使った言葉: ' + '、'.join(dict.fromkeys(kq)))
    t = df.iloc[i].copy()
    t.insert(0, '似ている度合い', s[i].round(3))
    show(t, hide_index=True)
    st.caption('同じ言葉が使われているかで比べています。意味が同じでも、言葉がまったく違うと見つかりません。')
    download(t, 'similar.csv')


# ---------- 10. 移り変わり ----------
def page_time(df, text, toks, docs):
    date = cols_of(df)[1]
    need(date, '日付の列がありません')
    a, b = st.columns(2)
    with a:
        c = pick('日付の列', date, key='tm:d')
    per = b.radio('単位', ['週', '月'], index=1, horizontal=True)
    from collections import Counter
    top = [w for w, _ in Counter(w for x in docs for w in set(x)).most_common(200)]
    ws = st.multiselect('言葉（8つまで）', top, default=top[:4], max_selections=8)
    need(ws, '言葉を選んでください')
    d = to_date(df[c])
    p = d.dt.to_period('M' if per == '月' else 'W').dt.start_time
    ok = p.notna() & text.ne('')
    need(ok.any(), '日付と文章の両方がある行がありません')
    Z = pd.DataFrame({w: [w in set(x) for x in docs] for w in ws}, index=df.index)[ok]
    n = Z.groupby(p[ok]).size()
    r = (Z.groupby(p[ok]).mean() * 100).round(1)
    m = r.rename_axis('期間').reset_index().melt('期間', var_name='言葉', value_name='割合(%)')
    chart(alt.Chart(m).mark_line(point=True).encode(x=alt.X('期間:T', title=None, axis=alt.Axis(format='%Y-%m' if per == '月' else '%m/%d', labelAngle=-45)), y='割合(%):Q', color=alt.Color('言葉:N', sort=ws, scale=alt.Scale(range=['#2F6FB5', '#D9822B', '#2E8B57', '#B23C6E', '#785EC8', '#8B5A2B', '#0096A0', '#6B7280']), legend=alt.Legend(orient='top', title=None)), tooltip=['期間:T', '言葉', '割合(%)']))
    t = r.assign(文章の数=n)
    t.index = t.index.strftime('%Y-%m' if per == '月' else '%Y-%m-%d')
    show(t.rename_axis('期間').reset_index(), hide_index=True)
    if (n < 30).any():
        st.caption('文章が30件未満の期間は、割合が偶然で大きく動きます。')


# ---------- 11. 自動分類 ----------
def page_ml(df, text, toks, docs):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
    from sklearn.model_selection import StratifiedGroupKFold, cross_val_predict
    from sklearn.pipeline import make_pipeline
    st.caption('分類済みの文章を学習して、まだ分類していない文章に自動で分類を付けます。')
    y = groups(df, 'ml:y', '当てたい列（正解が入っている列）')
    has = np.array([len(d) > 0 for d in docs])
    lab = df[y].notna().to_numpy() & has
    Y = df[y].astype('string').str.strip().astype(object)
    lab &= Y.fillna('').ne('').to_numpy()
    vc = Y[lab].value_counts()
    small = vc[vc < 10].index.tolist()
    if small:
        st.warning(f'10件未満の分類は学習に使いません: {"、".join(map(str, small))}')
        lab &= ~Y.isin(small).to_numpy()
    need(Y[lab].nunique() > 1, '10件以上ある分類が2つ以上必要です')
    if st.button('学習する', type='primary'):
        D = np.empty(len(docs), dtype=object)
        D[:] = docs
        A, B = D[lab], Y[lab].to_numpy()
        m = make_pipeline(TfidfVectorizer(analyzer=same, min_df=2, sublinear_tf=True), LogisticRegression(max_iter=2000, C=3, class_weight='balanced'))
        with st.spinner('学習中…'):
            # 同じ文章が学習側と確認側に分かれると成績が良く見えすぎるので、同じ文章はまとめて分ける
            grp = pd.factorize(text[lab])[0]
            try:
                cv = list(StratifiedGroupKFold(5, shuffle=True, random_state=SEED).split(A, B, grp))
                P = cross_val_predict(m, A, B, cv=cv)
            except ValueError:
                st.error('共通する言葉か、文章の種類が少なすぎて学習できません')
                return
            m.fit(A, B)
        base = pd.Series(B).value_counts(normalize=True).iloc[0]
        L = list(m.classes_)
        w, C = m[0].get_feature_names_out(), m[1].coef_
        C = np.vstack([-C[0], C[0]]) if len(L) == 2 else C
        S.tm = dict(key=(id(S.df), y, tuple(small)), model=m, y=y, acc=accuracy_score(B, P), f1=f1_score(B, P, average='macro'), base=base, n=len(B),
                    cm=pd.DataFrame(confusion_matrix(B, P, labels=L), index=[f'実際: {c}' for c in L], columns=[f'予測: {c}' for c in L]),
                    words=pd.DataFrame({'分類': L, '手がかりの言葉': ['、'.join(w[np.argsort(-c)[:12]]) for c in C]}))
    r = S.get('tm')
    if not r or r['key'] != (id(S.df), y, tuple(small)):
        return
    metrics([('正解率', f'{r["acc"]:.1%}'), ('基準', f'{r["base"]:.1%}'), ('F1（平均）', f'{r["f1"]:.3f}')])
    st.caption(f'{r["n"]:,}件を5つに分けて、学習に使っていない分で確かめた成績です。基準は「一番多い分類を答えるだけ」の正解率です。')
    show(r['cm'])
    show(r['words'], hide_index=True)
    todo = has & df[y].isna().to_numpy()
    if todo.any():
        st.write(f'「{y}」が空欄の **{int(todo.sum()):,}件** に、予測を付けられます。')
    p = pd.Series(None, index=df.index, dtype=object)
    q = pd.Series(np.nan, index=df.index)
    pr = r['model'].predict_proba([d for d, h in zip(docs, has) if h])
    p.iloc[np.flatnonzero(has)] = r['model'].classes_[pr.argmax(1)]
    q.iloc[np.flatnonzero(has)] = pr.max(1).round(3)
    st.caption('確信度が低いものは、人の目で確かめてください。正解が入っている行の予測は学習に使った後の答えなので、精度の確認には使えません。')
    add_cols(df, pd.DataFrame({f'{y}_予測': p, f'{y}_確信度': q}), '自動分類')


# ---------- 使い方（「❓ 使い方」を押したときだけ出る） ----------
START = '''**この順番で使います**

1. 「データを選ぶ」で、文章の列があるファイルを選ぶ（はじめてなら「サンプルデータで試す」）
2. 「分析する文章の列」が合っているか確かめる
3. 「文章の確認」→「よく出る言葉」の順に見る
4. いらない言葉があれば「言葉の設定」で外す
5. 知りたい処理を選ぶ

**どの処理を使う？**

| 知りたいこと | 処理 |
|---|---|
| 全体で何が話題？ | よく出る言葉・話題に分ける |
| 実際の文章を読みたい | 文を探す |
| 何と何が一緒に語られる？ | 言葉のつながり |
| 店舗や年代でちがう？ | グループの特徴 |
| 決めた分類で数えたい | ルールで分類 |
| 不満はどれくらい？ | 良い・悪い |
| 増えている話題は？ | 移り変わり |
| 人の分類をまねさせたい | 自動分類 |

**言葉の設定**（結果が大きく変わります）
- **集計しない言葉**: どの文章にも出る、意味のうすい言葉
- **同じ意味としてまとめる言葉**: 「スタッフ: 店員, 従業員」のように書く
- **分けずに1語として扱う言葉**: 商品名・店名など、途中で切れてしまう言葉

**一番大事なこと**: 数字だけで決めず、必ず「文を探す」で元の文章を読んでください。
'''
TROUBLE = '''**言葉が変なところで切れる**: 「言葉の設定」の「分けずに1語として扱う言葉」に入れます

**「美味しかった」が「美味しい」になる**: 同じ言葉として数えるために、形をそろえています

**時間がかかる**: 最初に文章を言葉に分けるとき、件数が多いと待ちます。2回目からは速くなります

**文章の列が出てこない**: 数値だけの列は選べません。Excelの1行目が列名になっているかも確かめてください

**まちがえて列を足した**: 「1つ前に戻す」を押します

**作業が消えた**: ページを閉じたり、しばらく放っておくと、中身は消えます。画面の一番下の「今の表をCSVで保存」で残してください

**個人情報**: インターネットに公開した版では、選んだファイルが外部のサーバーに送られます。自由回答には名前や電話番号が入りやすいので、消してから使ってください
'''
HELP = {
'文章の確認': '''
**できること**: 空欄・短すぎる文章・コピーの文章・個人情報らしい文字を調べます。

**見方**
- **同じ文章がある行**: 定型文や二重の登録かもしれません。多いと、その言葉が実際より多く見えます
- **文字数**: 短い文章ばかりなら、「話題に分ける」や「自動分類」はうまくいきにくくなります
- **個人情報らしい文字**: 出てきたら、元のファイルから消してから使います。名前や住所は見つけられません
''',
'よく出る言葉': '''
**できること**: 言葉を、出てくる文章の数が多い順に並べます。

**手順**
1. グラフを見て、いらない言葉を「言葉の設定」の「集計しない言葉」に足す
2. 同じ意味の言葉があれば、まとめる
3. ワードクラウドは、資料の見出し用に使う

**見方**: 順番は「出てくる文章の数」で決めています。1人が同じ言葉を何度も書いても、1件と数えます。

**注意**: 多く出る＝大事とは限りません。よい意味か悪い意味かも、ここでは分かりません。
''',
'文を探す': '''
**できること**: 言葉を含む文章を探して読みます。

**使い方**
- 複数の言葉はカンマで区切り、「どれかを含む」「すべて含む」を選びます
- 「美味しい」で探すと「美味しかった」も見つかります
- 下の表で、その言葉が出る割合を店舗や年代で比べられます

**おすすめ**: ほかの処理で気になる言葉を見つけたら、ここで10件くらい読んで、思ったとおりの意味で使われているかを確かめます。
''',
'言葉のつながり': '''
**できること**: 同じ文に一緒に出てくる言葉を、線でつないだ図にします。

**見方**
- 円が大きい: 多く出てくる言葉
- 線が太い: 一緒に出やすい
- 同じ色: まとまりの強い言葉
- 円の位置や、円どうしの近さには意味がありません

**調整**: ごちゃごちゃしたら「言葉の数」と「線の数」を減らします。
''',
'グループの特徴': '''
**できること**: ある店舗や年代に、ほかより多く出てくる言葉を見つけます。

**手順**
1. 「グループの列」を選ぶ
2. めずらしい言葉ばかり出るときは、「何件以上の文章に出る言葉を使うか」を大きくする

**見方**: 青がそのグループ、灰色がそれ以外の割合です。差が大きいほど、そのグループらしい言葉です。

**注意**: 件数が少ないグループでは、偶然の言葉も混ざります。「文を探す」で確かめてください。
''',
'ルールで分類': '''
**できること**: 決めた言葉が入っているかで、文章を分類します。理由を説明しやすい方法です。

**手順**
1. 1行に「分類名: 言葉, 言葉」と書く
2. 「どれにも入らない文章を見る」を開き、足りない言葉をルールに足す
3. 入らない文章が2〜3割くらいまで減ったら、「今の表に列を追加する」を押す

**知っておくこと**: 1つの文章が複数の分類に入ることがあるので、割合を足すと100%を超えます。
''',
'良い・悪い': '''
**できること**: 良い言葉と悪い言葉の数を比べて、文章を大まかに分けます。

**手順**
1. 「言葉の一覧を直す」を開き、自分のデータに合う言葉に直す
2. 「判定の中身」で文章を読み、まちがいが多ければ一覧を直す
3. 店舗や年代ごとの割合を比べる

**見方**: 「判定なし」は、一覧の言葉が出てこなかった文章です。普通の感想という意味ではありません。

**注意**: 皮肉や、「高い」のように場面で意味が変わる言葉は、正しく判定できません。1件ずつの判定より、グループの比較に使ってください。
''',
'話題に分ける': '''
**できること**: ルールを決めずに、似た内容の文章を自動で話題ごとにまとめます。

**手順**
1. 「話題の数」を5くらいから始める
2. 中心の言葉と文章の例を読み、話題に名前を付けられるか考える
3. 1つの話題に別の内容が混ざる → 数を増やす。似た話題が2つある → 減らす

**使い分け**: まずここで話題を見つけ、決まったら「ルールで分類」で数えると、説明しやすくなります。

**注意**: 短い文章や、20件より少ないデータには向きません。
''',
'似た文章': '''
**できること**: 入れた文章に似たものを探します。同じ内容の問い合わせや、過去の例を探すときに使います。

**使い方**: 1つの単語より、文で入れた方がよく見つかります。

**注意**: 使われている言葉で比べているので、意味が同じでも言葉がちがうと見つかりません。見つからないときは、言い方を変えてください。
''',
'移り変わり': '''
**できること**: 言葉が出る割合の、週ごと・月ごとの動きを見ます。日付の列が必要です。

**見方**: 縦の軸は件数ではなく割合です。文章の数が増えた月でも、公平に比べられます。

**注意**: 文章が30件より少ない期間は、偶然で大きく動きます。下の表の「文章の数」もいっしょに見てください。
''',
'自動分類': '''
**できること**: 人が分類した例を学習して、残りの文章に分類を付けます。

**準備**: 分類の列を作り、一部だけ人の手で入れておきます。1つの分類に10件以上必要で、50件くらいあると安定しやすくなります。残りは空欄のままにします。

**手順**
1. 「当てたい列」を選ぶ
2. 「学習する」を押す
3. 成績を見て、使えそうなら「今の表に列を追加する」を押す

**見方**
- **基準**: 一番多い分類だけを答えたときの正解率。これより十分に高くなければ使えません
- **確信度**: 低い行だけを人が見直すと、手間が減ります
- **手がかりの言葉**: おかしな言葉があれば、「集計しない言葉」に入れて学習し直します
'''}


@st.dialog('使い方', width='large')
def show_help(now):
    names = ['はじめに'] + list(HELP) + ['困ったとき']
    k = st.selectbox('見たい項目', names, index=names.index(now) if now in names else 0)
    st.markdown(START if k == 'はじめに' else TROUBLE if k == '困ったとき' else HELP[k])


def title_bar():
    """タイトルと使い方のボタン。データを選ぶ前は「はじめに」、選んだ後は今の処理の説明を最初に出す"""
    with st.container(horizontal=True, vertical_alignment='center', horizontal_alignment='distribute'):
        st.subheader(APP_TITLE or ' ', width='stretch')
        if st.button('❓ 使い方', key='help_btn'):
            show_help((S.get('page') or S.get('last_page') or 'x はじめに').split(' ', 1)[1] if 'df' in S else 'はじめに')


# ---------- 画面 ----------
PAGES = {'📋 文章の確認': page_check, '📊 よく出る言葉': page_freq, '🔎 文を探す': page_find, '🕸️ 言葉のつながり': page_net, '👥 グループの特徴': page_group, '🏷️ ルールで分類': page_rule,
         '👍 良い・悪い': page_senti, '🧩 話題に分ける': page_topic, '📝 似た文章': page_sim, '📈 移り変わり': page_time, '🤖 自動分類': page_ml}
title_bar()
with st.expander('データを選ぶ', expanded='df' not in S):
    f = st.file_uploader('CSV・Excel・テキスト（1行を1件として読みます）', type=['csv', 'xlsx', 'txt'], key='main_up')
    if f and S.get('file_id') != f.file_id:
        try:
            if f.name.lower().endswith('.txt'):
                raw = f.getvalue()
                try:
                    raw = raw.decode('utf-8-sig')
                except UnicodeDecodeError:
                    raw = raw.decode('cp932')
                t = pd.DataFrame({'文章': [x.strip() for x in raw.splitlines() if x.strip()]})
            else:
                t = read_table(f.getvalue(), f.name)
            if t.empty:
                raise ValueError('データの行がありません')
            load(t, f.name)
            S.file_id = f.file_id
            st.rerun()
        except Exception as e:
            st.error(f'読み込めませんでした: {e}')
    if st.button('サンプルデータで試す'):
        load(sample_data(), 'サンプル（架空のお店アンケート）')
        st.rerun()
if 'df' not in S:
    st.info('文章の列があるCSV・Excelか、テキストファイルを選ぶか、サンプルデータで試してください。')
    st.stop()
df = S.df
st.caption(f'{S.name}　{len(df):,}行 × {df.shape[1]}列')
cand = [c for c in df if not pt.is_numeric_dtype(df[c]) and not pt.is_datetime64_any_dtype(df[c]) and not is_date_like(df[c])]
need(cand, '文章の列がありません')
avg = {c: df[c].dropna().astype(str).head(500).str.len().mean() for c in cand}
order = sorted(cand, key=lambda c: -np.nan_to_num(avg[c]))
TEXT = st.selectbox('分析する文章の列', order, key='text:' + '|'.join(order)[:200])
with st.expander('言葉の設定（いらない言葉・同じ意味の言葉）'):
    S.kinds = st.multiselect('使う品詞', ['名詞', '動詞', '形容詞・形状詞', '副詞', '感動詞'], default=['名詞', '動詞', '形容詞・形状詞']) or ['名詞']
    S.stopset = set(words_of(st.text_area('集計しない言葉（カンマ区切り）', STOPWORDS, height=90)))
    syn = rule_lines(st.text_area('同じ意味としてまとめる言葉（1行に「まとめる名前: 言葉, 言葉」）', placeholder='スタッフ: 店員, 従業員', height=90))
    S.words = tuple(sorted({unicodedata.normalize('NFKC', w) for w in words_of(st.text_input('分けずに1語として扱う言葉（カンマ区切り）', placeholder='例: 公園通り店, 採用企画'))}))
SYN = {norm_word(w): k for k, ws in syn for w in ws}
TXT = df[TEXT].astype('string').fillna('').str.strip().astype(object)
need(TXT.ne('').any(), '文章がありません')
if len(df) > MAX_ROWS:
    st.warning(f'行が多いため、最初の {MAX_ROWS:,}行だけを使っています。')
    df, TXT = df.head(MAX_ROWS), TXT.head(MAX_ROWS)
TOKS = split_all(tuple(TXT), S.words)
DOCS = [[SYN.get(x[0], x[0]) for x in t if keep(x, S.kinds, S.stopset)] for t in TOKS]
if S.get('msg'):
    st.success(S.pop('msg'))
if S.history and st.button(f'↩️ 1つ前に戻す（{S.history[-1][0]}）'):
    S.df = S.history.pop()[1]
    st.rerun()
page = st.pills('処理', list(PAGES), default=list(PAGES)[0], key='page') or S.get('last_page', list(PAGES)[0])   # もう一度押して選択が外れても同じ画面のまま
S.last_page = page
st.divider()
need(any(DOCS), '集計できる言葉がありません。「言葉の設定」を見直してください')
PAGES[page](df, TXT, TOKS, DOCS)
st.divider()
download(S.df, 'text_data.csv', '今の表をCSVで保存')
