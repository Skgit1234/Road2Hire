from fastapi import APIRouter, Depends

from Api.profile import get_current_user
from Core.database import get_db
from Models.user import User
from Schemas.assistant import AssistantMessageRequest
from Services.assistant_service import send_message


router = APIRouter(prefix="/assistant", tags=["Career Assistant"])


@router.post("/messages")
def send_assistant_message(
    request: AssistantMessageRequest,
    user: User = Depends(get_current_user),
    db=Depends(get_db),
):
    return send_message(
        request=request,
        user=user,
        db=db,
    )