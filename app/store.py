"""SQLite on a single host or PostgreSQL behind replicas. No raw orders in the ledger."""

import hashlib
import secrets
import time
from contextlib import contextmanager

from sqlalchemy import (
    Column,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from engine.project import project
from parcelcut_sdk.codec import fingerprint
from parcelcut_sdk.identity import PERMISSIONS, Challenge, Grant, Roster, verify

meta = MetaData()
config = Table(
    "pc_config",
    meta,
    Column("id", Integer, primary_key=True),
    Column("version", Integer, nullable=False),
    Column("deployment", String(64), nullable=False),
)
members = Table(
    "pc_members",
    meta,
    Column("actor", String(40), primary_key=True),
    Column("store", String(40), nullable=False),
    Column("active", Integer, nullable=False),
)
pending = Table(
    "pc_pending",
    meta,
    Column("id", String(64), primary_key=True),
    Column("actor", String(40), nullable=False),
    Column("expires", Integer, nullable=False),
)
grants = Table(
    "pc_grants",
    meta,
    Column("id", String(64), primary_key=True),
    Column("actor", String(40), nullable=False),
    Column("action", String(24), nullable=False),
    Column("binding", String(64), nullable=False),
    Column("expires", Integer, nullable=False),
)
audit = Table(
    "pc_audit",
    meta,
    Column("seq", Integer, primary_key=True),
    Column("at", Integer, nullable=False),
    Column("store", String(40), nullable=False),
    Column("actor", String(40), nullable=False),
    Column("action", String(24), nullable=False),
    Column("code", String(36), nullable=False),
    Column("risk", Integer),
    Column("unknown", Integer),
    Column("reference", String(40)),
)
Index("pc_events", audit.c.store, audit.c.seq)
for table in (pending, grants):
    Index("pc_" + table.name + "_expiry", table.c.expires)
    Index("pc_" + table.name + "_actor", table.c.actor)


class Forbidden(Exception):
    pass


class Offline(Exception):
    pass


def token_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Store:
    def __init__(self, url, roster: Roster, clock=time.time):
        self.roster, self.clock = roster, clock
        self.sqlite = url.startswith("sqlite:///")
        if not self.sqlite and not url.startswith("postgresql+psycopg://"):
            raise ValueError("database profile")
        params = (
            {"timeout": 5}
            if self.sqlite
            else {"connect_timeout": 5, "options": "-c statement_timeout=5000 -c lock_timeout=3500"}
        )
        self.engine = create_engine(
            url,
            connect_args=params,
            pool_pre_ping=True,
            hide_parameters=True,
            # SQLite has one writer. Queue here rather than racing file locks.
            pool_size=1 if self.sqlite else 4,
            max_overflow=0 if self.sqlite else 4,
            pool_timeout=6,
        )

    def close(self):
        self.engine.dispose()

    def initialize(self):
        with self.engine.begin() as db:
            if self.sqlite:
                if db.exec_driver_sql("PRAGMA journal_mode=WAL").scalar() != "wal":
                    raise Offline()
                db.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                db.exec_driver_sql("SELECT pg_advisory_xact_lock(69124971)")
            meta.create_all(db)
            make = sqlite_insert if self.sqlite else pg_insert
            db.execute(
                make(config)
                .values(id=1, version=1, deployment=self.roster.deployment)
                .on_conflict_do_nothing()
            )
            self.check(db)
            for actor, m in self.roster.members.items():
                db.execute(
                    make(members)
                    .values(actor=actor, store=m.store, active=1)
                    .on_conflict_do_nothing()
                )

    def check(self, db):
        if db.execute(
            select(config.c.version, config.c.deployment).where(config.c.id == 1)
        ).one_or_none() != (1, self.roster.deployment):
            raise Offline()

    def ready(self):
        with self.engine.connect() as db:
            self.check(db)
            db.execute(select(audit.c.seq).limit(1)).first()
            if db.scalar(select(func.count()).select_from(members)) != len(self.roster.members):
                raise Offline()

    @contextmanager
    def tx(self, label, actor):
        denied = False
        with self.engine.begin() as db:
            if self.sqlite:
                db.exec_driver_sql("BEGIN IMMEDIATE")
            self.check(db)
            member = self.roster.members.get(actor)
            row = {
                "store": member.store if member else "unknown",
                "actor": actor if member else "unknown",
                "action": label,
                "code": "ok",
                "risk": None,
                "unknown": None,
                "reference": None,
            }
            try:
                yield db, row
            except Forbidden:
                row.update(code="refused", risk=100)
                denied = True
            db.execute(insert(audit).values(at=int(self.clock()), **row))
        if denied:
            raise Forbidden()

    def lock(self, db, actor, store, action):
        m = self.roster.members.get(actor)
        if not m or m.store != store or action not in PERMISSIONS[m.role]:
            raise Forbidden()
        active = db.scalar(
            select(members.c.active)
            .where(members.c.actor == actor, members.c.store == store)
            .with_for_update()
        )
        if active != 1:
            raise Forbidden()
        return m

    def issue(self, intent):
        with self.tx("challenge", intent.actor) as (db, _):
            self.lock(db, intent.actor, intent.store, intent.action)
            now = int(self.clock())
            for tab in (pending, grants):
                db.execute(delete(tab).where(tab.c.actor == intent.actor, tab.c.expires <= now))
            if (
                db.scalar(
                    select(func.count()).select_from(pending).where(pending.c.actor == intent.actor)
                )
                >= 64
            ):
                raise Forbidden()
            c = Challenge(
                **intent.model_dump(),
                deployment=self.roster.deployment,
                expires=now + 30,
                nonce=secrets.token_urlsafe(32),
            )
            db.execute(
                insert(pending).values(
                    id=fingerprint(c.model_dump()), actor=c.actor, expires=c.expires
                )
            )
            return c

    def exchange(self, proof):
        c = proof.data
        with self.tx("exchange", c.actor) as (db, _):
            m = self.lock(db, c.actor, c.store, c.action)
            token_id = fingerprint(c.model_dump())
            used = db.scalar(
                delete(pending)
                .where(pending.c.id == token_id, pending.c.actor == c.actor)
                .returning(pending.c.id)
            )
            now = int(self.clock())
            if (
                not used
                or c.expires <= now
                or c.deployment != self.roster.deployment
                or not verify(proof, m.key)
            ):
                raise Forbidden()
            g = Grant(token=secrets.token_urlsafe(32), expires=now + 45)
            db.execute(
                insert(grants).values(
                    id=token_hash(g.token),
                    actor=c.actor,
                    action=c.action,
                    binding=c.digest,
                    expires=g.expires,
                )
            )
            return g

    def invoke(self, token, action, body, plan):
        hashed = token_hash(token)
        with self.engine.connect() as lookup:
            who = lookup.scalar(select(grants.c.actor).where(grants.c.id == hashed))
        with self.tx(action, who or "unknown") as (db, event):
            if not who:
                raise Forbidden()
            # Serialize every protected call with any retirement of this member.
            self.lock(db, who, body.store, action)
            g = db.execute(
                delete(grants)
                .where(grants.c.id == hashed)
                .returning(grants.c.action, grants.c.binding, grants.c.expires)
            ).first()
            if (
                not g
                or g.action != action
                or g.expires <= int(self.clock())
                or g.binding != fingerprint(body.model_dump())
            ):
                raise Forbidden()
            if action == "retire":
                target = self.roster.members.get(body.member)
                if not target or target.store != body.store or target.role == "admin":
                    raise Forbidden()
                db.execute(update(members).where(members.c.actor == body.member).values(active=0))
                for table in (pending, grants):
                    db.execute(delete(table).where(table.c.actor == body.member))
                event["reference"] = body.member
                return {"retired": body.member}
            if action == "audit":
                records = db.execute(
                    select(audit)
                    .where(audit.c.store == body.store)
                    .order_by(audit.c.seq.desc())
                    .limit(100)
                )
                return {"events": [dict(r) for r in records.mappings()]}
            if action == "metrics":
                summary = db.execute(
                    select(audit.c.code, func.count())
                    .where(audit.c.store == body.store)
                    .group_by(audit.c.code)
                )
                return {
                    "events": dict(summary.all()),
                    "retired": db.scalar(
                        select(func.count())
                        .select_from(members)
                        .where(members.c.store == body.store, members.c.active == 0)
                    ),
                }
            result = project(
                plan,
                body.purpose,
                body.customer_id,
                body.order_id,
                body.order,
                authorized=plan.revision == self.roster.revision,
            )
            event.update(
                code="released" if result.accepted else "held",
                risk=result.risk,
                unknown=result.unclassified,
            )
            return result
