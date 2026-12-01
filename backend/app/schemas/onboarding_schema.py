from pydantic import BaseModel


class LaunchFinalizeRequest(BaseModel):
    publishWebsite: bool = True
    allowWarnings: bool = True
