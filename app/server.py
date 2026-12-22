from contextlib import AsyncExitStack, asynccontextmanager, closing
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import ai, auth, calibrate, judgments, manual, oauth, review, vocab, web, workflow
from .ai_step import AIStep, Busy
from .articles import ArticleStore
from .config import Settings
from .db import connect
from .dictionary import Dictionary
from .extract import SUPPORTED
from .providers import Providers

STATIC = Path(__file__).parent / "static"


class UrlIn(BaseModel):
    url: str


class SelectionIn(BaseModel):
    selected: list[str] = []
    proper_selected: list[str] = []
    shown: list[str] | None = None


class AnswerIn(BaseModel):
    word: str
    known: bool


class MarkIn(BaseModel):
    lemma: str
    sentence: int | None = None
    action: str


class PhraseIn(BaseModel):
    para: int
    start: int
    end: int


class TranslateIn(BaseModel):
    sentence: int


class PointIn(BaseModel):
    sentence: int
    point: int


class ClickIn(BaseModel):
    entry_ids: list[int]


class StateIn(BaseModel):
    state: str


class MeaningIn(BaseModel):
    meaning: str
    note: str = ""


class RateIn(BaseModel):
    rating: int


class ManualIn(BaseModel):
    text: str
    meaning: str = ""
    note: str = ""
    sentence: str = ""
    translation: str = ""


class DraftIn(BaseModel):
    text: str
    sentence: str = ""


class SentenceIn(BaseModel):
    sentence: str
    translation: str = ""


class PhraseAddIn(BaseModel):
    text: str
    meaning: str = ""
    sentence: str = ""


class AIChoiceIn(BaseModel):
    provider: str
    model: str = ""


class CallbackIn(BaseModel):
    url: str


def create_app(settings: Settings | None = None, ask_for=None, mcp_url=None) -> FastAPI:
    """Signs users in and hands each request to the app of its user. Without a password, all is the owner's.

    ask_for(settings, owner): the AI call of one user (see ai.py). Without it there is no AI step (tests).
    mcp_url: the app's public address; given, the ChatGPT tools are served on <mcp_url>/mcp."""
    settings = settings or Settings()
    accounts = auth.Accounts(settings) if settings.auth_path.exists() else None
    dictionary = Dictionary(settings.ecdict_path)  # shared
    apps, tools = {}, []
    for name in accounts or [auth.OWNER]:
        owner = name == auth.OWNER
        own = settings if owner else settings.user(name)
        mcp = None
        if mcp_url:
            from . import mcp_server
            mcp = mcp_server.http_app(mcp_server.build(own.db_path, dictionary), mcp_url)
            tools.append(mcp)
        apps[name] = user_app(own, dictionary, ask_for(own, owner) if ask_for else None, mcp)

    @asynccontextmanager
    async def lifespan(_):
        async with AsyncExitStack() as stack:
            for t in tools:
                await stack.enter_async_context(t.router.lifespan_context(t))
            yield

    app = FastAPI(title="Preread", lifespan=lifespan, openapi_url=None)
    if accounts:
        grants = oauth.OAuth(accounts, mcp_url) if mcp_url else None
        auth.install(app, accounts, STATIC / "login.html", grants)
        if grants:
            oauth.install(app, grants, STATIC / "oauth.html")
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/api/me")
    def me(request: Request):
        return {"user": request.scope.get(auth.USER)}

    async def to_user(scope, receive, send):
        name = scope.get(auth.USER) if accounts else auth.OWNER
        target = apps[name] if name else PlainTextResponse("Not Found", 404)  # a public path that is no page
        await target(scope, receive, send)

    app.mount("/", to_user)
    return app


def user_app(settings: Settings, dictionary: Dictionary, ask, mcp) -> FastAPI:
    """Everything of one user. It knows no other user's folder."""
    store = ArticleStore(settings.reading_dir)
    app = FastAPI(title="vocab")
    if mcp:
        app.router.routes.extend(mcp.routes)
    step = AIStep(store, settings.db_path, dictionary, ask) if ask else None

    def db():
        return closing(connect(settings.db_path))

    with db() as conn:  # articles imported before phrases and senses joined the reviews by themselves
        for m in store.list():
            if m.get("stage") == "study":
                workflow.queue_candidates(store, conn, m["slug"])

    def need(slug):
        if not store.exists(slug):
            raise HTTPException(404, "article not found")

    def with_ai(meta):
        return {**meta, "ai_running": bool(step) and step.running(meta["slug"])}

    def entry_or_404(conn, entry_id):
        e = vocab.get_entry(conn, entry_id)
        if not e:
            raise HTTPException(404, "entry not found")
        return e

    for page in ("index", "article", "review", "vocab", "calibrate", "settings"):
        route = "/" if page == "index" else f"/{page}"
        app.add_api_route(route, (lambda p=page: FileResponse(STATIC / f"{p}.html")),
                          methods=["GET"], include_in_schema=False)

    # ----- which AI does the AI step -----
    def providers() -> Providers:
        if not isinstance(ask, Providers):
            raise HTTPException(400, "AI 没有开启")
        return ask

    def here(request):
        """The browser is on this computer, not behind the public address."""
        return request.url.hostname in ("127.0.0.1", "localhost")

    def finish_chatgpt(query):
        providers().chatgpt.finish_login({k: v[0] for k, v in parse_qs(query).items()})

    @app.get("/api/ai")
    def ai_settings():
        return providers().view()

    @app.put("/api/ai")
    def choose_ai(body: AIChoiceIn):
        try:
            providers().choose(body.provider, body.model)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/ai/login")
    def ai_login(body: AIChoiceIn, request: Request):
        """ChatGPT: the address to open. Claude: opens the browser by itself."""
        if body.provider == "chatgpt":
            port = (request.url.port or 80) if here(request) else 1455
            return {"url": providers().chatgpt.start_login(port), "paste": not here(request)}
        if not here(request):
            raise HTTPException(400, "请在服务器的终端运行 claude auth login")
        try:
            providers().login_claude()
        except ai.AIError as e:
            raise HTTPException(502, str(e))
        return {"url": None, "paste": False}

    @app.post("/api/ai/callback")
    def ai_callback(body: CallbackIn):
        try:
            finish_chatgpt(urlsplit(body.url.strip()).query)
        except (ai.AIError, ValueError) as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.get("/auth/callback", include_in_schema=False)
    def chatgpt_callback(request: Request):
        try:
            finish_chatgpt(request.url.query)
        except ai.AIError as e:
            return RedirectResponse("/settings?error=" + quote(str(e)), 303)
        return RedirectResponse("/settings", 303)

    @app.post("/api/ai/logout")
    def ai_logout(body: AIChoiceIn):
        if body.provider != "chatgpt":
            raise HTTPException(400, "Claude 请在终端用 claude auth logout 退出")
        providers().chatgpt.logout()
        return {"ok": True}

    # ----- articles -----
    @app.get("/api/articles")
    def list_articles():
        return [with_ai(m) for m in store.list()]

    @app.post("/api/articles")
    def upload(file: UploadFile = File(...)):
        ext = Path(file.filename or "").suffix.lower()
        if ext not in SUPPORTED:
            raise HTTPException(400, f"不支持的文件类型：{ext}")
        return add_article(file.filename, file.file.read())

    @app.post("/api/articles/url")
    def add_url(body: UrlIn):
        """A web page becomes a Markdown article."""
        try:
            url, page = web.fetch(body.url)
            title, md = web.to_markdown(page)
        except web.WebError as e:
            raise HTTPException(400, str(e))
        return add_article("original.md", md.encode("utf-8"), title or urlsplit(url).netloc, url)

    def add_article(filename, data, title=None, url=None):
        slug = store.create(filename, data, title, url)
        try:
            with db() as conn:
                workflow.ingest(store, conn, slug, dictionary)
        except Exception as e:  # parsing failures are reported to the user
            try:
                store.delete(slug)
            except OSError:
                pass
            raise HTTPException(400, f"解析失败：{e}")
        return store.meta(slug)

    @app.get("/api/articles/{slug}")
    def get_article(slug: str):
        need(slug)
        return with_ai(store.meta(slug))

    @app.post("/api/articles/{slug}/prep")
    def run_ai_step(slug: str):
        """Blocks until the AI step is done (about a minute)."""
        warnings = call_ai(slug, lambda: step.run(slug))
        return {**with_ai(store.meta(slug)), "warnings": warnings}

    @app.post("/api/articles/{slug}/more")
    def find_more(slug: str):
        """Another batch of phrases and senses for a finished article. Blocks like the AI step."""
        return {"added": call_ai(slug, lambda: step.more(slug))}

    @app.post("/api/articles/{slug}/translate")
    def translate(slug: str, body: TranslateIn):
        """Blocks until the sentence is translated; the read view then has it."""
        call_ai(slug, lambda: step.translate(slug, body.sentence))
        return {"ok": True}

    @app.post("/api/articles/{slug}/translate/learn")
    def learn_point(slug: str, body: PointIn):
        need(slug)
        try:
            with db() as conn:
                return {"id": workflow.learn_point(store, conn, slug, body.sentence, body.point)}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/articles/{slug}/phrases/explained")
    def explained_phrase(slug: str, body: PhraseIn):
        """The AI completes and explains the selected phrase. Blocks until it is added; returns its card."""
        return call_ai(slug, lambda: step.phrase(slug, body.para, body.start, body.end))

    @app.post("/api/articles/{slug}/explain")
    def explain_added(slug: str):
        """Explains what was added by hand. Blocks; returns the cards."""
        return call_ai(slug, lambda: step.explain(slug))

    def call_ai(slug, work):
        need(slug)
        if not step:
            raise HTTPException(400, "AI 没有开启")
        try:
            result = work()
        except Busy:
            raise HTTPException(409, "这篇文章正在处理")
        except ai.AIError as e:
            raise HTTPException(502, str(e))
        except (ValueError, KeyError, TypeError) as e:
            raise HTTPException(502, f"返回的内容无法导入：{e}")
        need(slug)
        return result

    @app.delete("/api/articles/{slug}")
    def delete_article(slug: str):
        need(slug)
        try:
            store.delete(slug)
        except OSError as e:
            raise HTTPException(409, f"删除失败，文件可能被占用：{e}")
        return {"ok": True}

    @app.get("/api/articles/{slug}/file/{path:path}")
    def article_file(slug: str, path: str):
        need(slug)
        base = store.path(slug).resolve()
        f = (base / path).resolve()
        if base not in f.parents or not f.is_file():
            raise HTTPException(404)
        return FileResponse(f)

    @app.get("/api/articles/{slug}/candidates")
    def candidates(slug: str):
        need(slug)
        with db() as conn:
            return workflow.candidates_view(store, conn, slug, dictionary)

    @app.post("/api/articles/{slug}/selection")
    def selection(slug: str, body: SelectionIn):
        need(slug)
        try:
            with db() as conn:
                workflow.submit_selection(store, conn, slug, body.selected, body.proper_selected,
                                          shown=body.shown)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return store.meta(slug)

    @app.get("/api/articles/{slug}/study")
    def study(slug: str):
        need(slug)
        with db() as conn:
            return workflow.study_view(store, conn, slug, dictionary)

    @app.post("/api/articles/{slug}/drop/{lemma}/undo")
    def undo_drop(slug: str, lemma: str):
        need(slug)
        try:
            with db() as conn:
                return {"created": workflow.undo_drop(store, conn, slug, lemma)}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/articles/{slug}/drop/{lemma}")
    def drop(slug: str, lemma: str):
        need(slug)
        try:
            with db() as conn:
                workflow.drop_word(store, conn, slug, lemma)
        except ValueError as e:
            raise HTTPException(400, "已经复习过，不能撤回" if "reviewed" in str(e) else str(e))
        return {"ok": True}

    @app.get("/api/articles/{slug}/read")
    def read(slug: str):
        need(slug)
        with db() as conn:
            return workflow.read_view(store, conn, slug)

    @app.post("/api/articles/{slug}/mark")
    def mark(slug: str, body: MarkIn):
        need(slug)
        try:
            with db() as conn:
                return {"id": workflow.mark_word(store, conn, slug, body.lemma, body.sentence, body.action)}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/articles/{slug}/phrases")
    def phrase(slug: str, body: PhraseIn):
        need(slug)
        try:
            with db() as conn:
                return {"id": workflow.add_user_phrase(store, conn, slug, body.para, body.start, body.end)}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/articles/{slug}/clicked")
    def clicked(slug: str, body: ClickIn):
        need(slug)
        workflow.record_click(store, slug, body.entry_ids)
        return {"ok": True}

    @app.post("/api/articles/{slug}/done")
    def done(slug: str):
        need(slug)
        with db() as conn:
            return {"reviewed": workflow.finish_reading(store, conn, slug),
                    "to_explain": len(workflow.to_explain(store, conn, slug)) if step else 0}

    # ----- dictionary / entries -----
    @app.get("/api/dict/{word}")
    def dict_word(word: str):
        with db() as conn:
            return workflow.word_info(conn, dictionary, word)

    @app.post("/api/entries/{entry_id}/study")
    def study_entry(entry_id: int):
        with db() as conn:
            entry_or_404(conn, entry_id)
            return review.start_learning(conn, entry_id)

    @app.post("/api/entries/{entry_id}/unstudy")
    def unstudy_entry(entry_id: int):
        with db() as conn:
            entry_or_404(conn, entry_id)
            try:
                review.undo_study(conn, entry_id)
            except ValueError as e:
                raise HTTPException(400, "已经复习过，不能撤销" if "reviewed" in str(e) else str(e))
        return {"ok": True}

    @app.post("/api/entries/{entry_id}/state")
    def set_state(entry_id: int, body: StateIn):
        with db() as conn:
            e = entry_or_404(conn, entry_id)
            if e["type"] == "word" and e["parent_id"] == 0 and body.state in ("known", "new", "learning"):
                judgments.record(conn, [(e["text"], body.state == "known")], "manual")
            if body.state == "learning":
                return review.start_learning(conn, entry_id)
            try:
                vocab.set_state(conn, entry_id, body.state)
            except ValueError as e:
                raise HTTPException(400, str(e))
            return {"id": entry_id, "state": body.state}

    @app.post("/api/entries/{entry_id}/meaning")
    def set_meaning(entry_id: int, body: MeaningIn):
        with db() as conn:
            entry_or_404(conn, entry_id)
            vocab.update_meaning(conn, entry_id, body.meaning.strip(), body.note.strip())
        return {"ok": True}

    @app.delete("/api/entries/{entry_id}")
    def delete_entry(entry_id: int):
        with db() as conn:
            entry_or_404(conn, entry_id)
            vocab.delete_entry(conn, entry_id)
        return {"ok": True}

    # ----- review / vocab -----
    @app.get("/api/review/due")
    def due(extra: int = Query(0, ge=0, le=50)):
        with db() as conn:
            cards = workflow.review_cards(conn, dictionary, extra=extra)
            return {"cards": cards, "waiting": review.ready_count(conn) - len(cards)}

    @app.get("/api/review/today")
    def rated_today():
        with db() as conn:
            return [{"id": e["id"], "type": e["type"], "display": vocab.display_text(conn, e), "meaning": e["meaning"],
                     "rating": e["rating"], "state": e["state"], "due": e["due"]} for e in review.rated_today(conn)]

    @app.post("/api/review/{entry_id}")
    def rate(entry_id: int, body: RateIn):
        if body.rating not in (review.AGAIN, review.HARD, review.GOOD):
            raise HTTPException(400, "rating must be 1, 2 or 3")
        with db() as conn:
            entry_or_404(conn, entry_id)
            try:
                return review.rate(conn, entry_id, body.rating)
            except ValueError as e:
                raise HTTPException(400, str(e))

    # ----- calibration -----
    def calibration(conn):
        return {"word": calibrate.next_word(conn, dictionary),
                "summary": calibrate.summary(conn, dictionary)}

    @app.get("/api/calibrate/next")
    def calibrate_next():
        with db() as conn:
            return calibration(conn)

    @app.post("/api/calibrate/answer")
    def calibrate_answer(body: AnswerIn):
        with db() as conn:
            calibrate.answer(conn, body.word, body.known)
            return calibration(conn)

    @app.get("/api/vocab")
    def vocab_list(q: str = "", type: str = "", state: str = "", offset: int = 0,
                   date_from: str = "", date_to: str = "", source: str = "", tz: int = 0):
        f = dict(q=q, type_=type or None, state=state or None, date_from=date_from,
                 date_to=date_to, source=source, tz_minutes=tz)
        with db() as conn:
            return {"items": vocab.search(conn, limit=50, offset=offset, **f),
                    "days": vocab.day_counts(conn, **f) if offset == 0 else None,
                    "stats": vocab.stats(conn)}

    @app.get("/api/vocab/sources")
    def vocab_sources():
        with db() as conn:
            return manual.sources(conn)

    # ----- manual adding / editing -----
    @app.get("/api/lookup")
    def lookup(q: str):
        if not q.strip():
            raise HTTPException(400, "请输入单词")
        with db() as conn:
            return manual.lookup(conn, dictionary, q)

    @app.post("/api/manual")
    def manual_add(body: ManualIn):
        with db() as conn:
            try:
                eid = manual.add(conn, dictionary, body.text, body.meaning, body.note,
                                 body.sentence, body.translation)
            except ValueError as e:
                raise HTTPException(400, str(e))
            return manual.lookup(conn, dictionary, vocab.get_entry(conn, eid)["text"])

    @app.post("/api/manual/draft")
    def manual_draft(body: DraftIn):
        """The AI fills in the add form; nothing is saved until the user adds it. Blocks."""
        if not step:
            raise HTTPException(400, "AI 没有开启")
        try:
            return step.draft(body.text, body.sentence)
        except Busy:
            raise HTTPException(409, "正在补全这一条")
        except ai.AIError as e:
            raise HTTPException(502, str(e))
        except ValueError as e:
            raise HTTPException(400 if not body.text.strip() else 502, str(e))

    @app.post("/api/entries/{entry_id}/sentences")
    def add_sentence(entry_id: int, body: SentenceIn):
        with db() as conn:
            entry_or_404(conn, entry_id)
            try:
                manual.add_sentence(conn, entry_id, body.sentence, body.translation)
            except ValueError as e:
                raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/api/entries/{entry_id}/phrases")
    def add_word_phrase(entry_id: int, body: PhraseAddIn):
        with db() as conn:
            e = entry_or_404(conn, entry_id)
            try:
                manual.add_phrase(conn, dictionary, body.text, body.meaning, sentence=body.sentence,
                                  word_id=e["id"] if e["type"] == "word" else None)
            except ValueError as err:
                raise HTTPException(400, str(err))
        return {"ok": True}

    @app.post("/api/occurrences/{occ_id}")
    def edit_occurrence(occ_id: int, body: SentenceIn):
        with db() as conn:
            try:
                manual.update_occurrence(conn, occ_id, body.sentence, body.translation)
            except ValueError as e:
                raise HTTPException(400, str(e))
        return {"ok": True}

    @app.delete("/api/occurrences/{occ_id}")
    def delete_occurrence(occ_id: int):
        with db() as conn:
            manual.delete_occurrence(conn, occ_id)
        return {"ok": True}

    return app
