"""Short transactions for teaching sessions, AI turns and one daily card per scope."""
from sqlalchemy import and_, func, select

from app.entities import (
    AiSession, AiTurn, AppConfig, DailyCard, PracticeSession, ScoreRun, TrainingScore,
)


class TeachingRepository:
    def __init__(self, db):
        self.db = db

    async def active_apps(self, *scenes):
        rows = await self.db.execute(select(AppConfig.scene, AppConfig.id, AppConfig.provider_alias).where(
            AppConfig.scene.in_(scenes), AppConfig.status == 1, AppConfig.archived == 0,
        ))
        return {r.scene: r for r in rows}

    async def live_count(self, emp_id, now):
        stmt = select(func.count(AiSession.id)).where(
            AiSession.emp_id == emp_id, AiSession.status == "OPEN", AiSession.expires_at > now,
        )
        return await self.db.scalar(stmt)

    def create_session(self, session_id, emp_id, app_id, expires_at):
        self.db.add(AiSession(id=session_id, emp_id=emp_id, app_id=app_id, expires_at=expires_at))

    async def lock_session(self, session_id, emp_id):
        stmt = select(AiSession).where(
            AiSession.id == session_id, AiSession.emp_id == emp_id,
        ).with_for_update()
        return await self.db.scalar(stmt)

    async def recent_turns(self, session_id, limit=5):
        stmt = (
            select(AiTurn).where(AiTurn.session_id == session_id)
            .order_by(AiTurn.turn_no.desc()).limit(limit).with_for_update()
        )
        return (await self.db.scalars(stmt)).all()

    async def insert_turn(self, turn_id, session_id, turn_no, text):
        self.db.add(AiTurn(id=turn_id, session_id=session_id, turn_no=turn_no, user_text=text))
        await self.db.flush()

    async def end_turn(self, turn_id, now, status, *, answer=None, sources=None, code=None):
        row = await self.db.scalar(select(AiTurn).where(AiTurn.id == turn_id).with_for_update())
        if not row or row.status != "STREAMING":
            return False
        row.finished_at, row.status, row.error_code = now, status, code
        row.answer_text, row.sources = answer, sources
        await self.db.flush()
        return True

    async def latest_low_dimension(self, emp_id):
        # The lowest current dimension of the most recent published attempt.
        stmt = (
            select(TrainingScore.dim_id)
            .select_from(PracticeSession)
            .join(ScoreRun, and_(
                ScoreRun.session_id == PracticeSession.id,
                ScoreRun.run_no == PracticeSession.current_run_no,
            ))
            .join(TrainingScore, and_(
                TrainingScore.session_id == ScoreRun.session_id, TrainingScore.run_no == ScoreRun.run_no,
            ))
            .where(PracticeSession.emp_id == emp_id, PracticeSession.status == "COMPLETED",
                   PracticeSession.total_score.is_not(None), ScoreRun.status == "SUCCEEDED")
            .order_by(PracticeSession.completed_at.desc(), PracticeSession.id.desc(),
                      TrainingScore.score, TrainingScore.dim_id)
            .limit(1)
        )
        return await self.db.scalar(stmt)

    async def lock_card(self, emp_id, day, digest):
        return await self.db.scalar(select(DailyCard).where(
            DailyCard.emp_id == emp_id, DailyCard.card_date == day, DailyCard.scope_digest == digest,
        ).with_for_update().execution_options(populate_existing=True))

    def add_card(self, card_id, emp_id, day, digest):
        row = DailyCard(id=card_id, emp_id=emp_id, card_date=day, scope_digest=digest)
        self.db.add(row)
        return row

    async def claim(self, row, token, until):
        row.status, row.owner_token, row.lease_until = "GENERATING", token, until
        await self.db.flush()

    async def publish(self, row, status, title, content, resources, now):
        row.title, row.content, row.resources = title, content, resources
        row.status, row.generated_at = status, now
        row.owner_token, row.lease_until = None, None
        await self.db.flush()
