from app.contracts import ErrorReply, FindReply, FindRequest, unsupported


async def find(request: FindRequest) -> FindReply | ErrorReply:
    return unsupported()
