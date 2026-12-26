from app.contracts import (
    ErrorReply, InspectReply, InspectRequest, OpenReply, OpenRequest, unsupported,
)


async def inspect(request: InspectRequest) -> InspectReply | ErrorReply:
    return unsupported()


async def open_slice(request: OpenRequest) -> OpenReply | ErrorReply:
    return unsupported()
