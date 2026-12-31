from fastapi import APIRouter

from app.api.v1 import api_keys, auth, endpoints, events

router = APIRouter()
router.include_router(auth.router)
router.include_router(api_keys.router)
router.include_router(endpoints.router)
router.include_router(events.router)
