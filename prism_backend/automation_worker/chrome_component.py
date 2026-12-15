from fastapi import APIRouter
import asyncio
router=APIRouter()
@router.post("/components/google-chrome/open")
async def open_chrome():
    from tools.google_chrome_linux import launch
    return await asyncio.to_thread(launch)
