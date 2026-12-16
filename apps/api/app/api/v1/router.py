from fastapi import APIRouter

from app.api.v1.agent_lists import router as agent_lists_router
from app.api.v1.agent_coverage import router as agent_coverage_router
from app.api.v1.agents import router as agents_router
from app.api.v1.auth import router as auth_router
from app.api.v1.calls import router as calls_router
from app.api.v1.checkins import router as checkins_router
from app.api.v1.collation import router as collation_router
from app.api.v1.election_admin import router as election_admin_router
from app.api.v1.election_days import router as election_days_router
from app.api.v1.elections import router as elections_router
from app.api.v1.geography import router as geography_router
from app.api.v1.health import router as health_router
from app.api.v1.incidents import router as incidents_router
from app.api.v1.executive import router as executive_router
from app.api.v1.inec import router as inec_router
from app.api.v1.me import router as me_router
from app.api.v1.photos import router as photos_router
from app.api.v1.polling_unit_detail import router as polling_unit_detail_router
from app.api.v1.results import router as results_router
from app.api.v1.results_summary import router as results_summary_router
from app.api.v1.results_national import router as results_national_router
from app.api.v1.situation import router as situation_router
from app.api.v1.inec_comparison import router as inec_comparison_router
from app.api.v1.live import router as live_router
from app.api.v1.users import router as users_router
from app.api.v1.sms import router as sms_router
from app.api.v1.sheet_warnings import router as sheet_warnings_router

api_router = APIRouter()

api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(me_router)
api_router.include_router(photos_router)
api_router.include_router(sheet_warnings_router)
api_router.include_router(results_summary_router)
api_router.include_router(results_national_router)
api_router.include_router(results_router)
api_router.include_router(checkins_router)
api_router.include_router(elections_router)
api_router.include_router(election_days_router)
api_router.include_router(election_admin_router)
api_router.include_router(geography_router)
api_router.include_router(polling_unit_detail_router)
api_router.include_router(agent_lists_router)
api_router.include_router(agent_coverage_router)
api_router.include_router(agents_router)
api_router.include_router(calls_router)
api_router.include_router(users_router)
api_router.include_router(inec_router)
api_router.include_router(situation_router)
api_router.include_router(inec_comparison_router)
api_router.include_router(collation_router)
api_router.include_router(incidents_router)
api_router.include_router(executive_router)
api_router.include_router(sms_router)
api_router.include_router(live_router)
