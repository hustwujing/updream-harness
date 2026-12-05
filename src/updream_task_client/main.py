import uvicorn

from .app import ClientSettings


def run():
    settings=ClientSettings()
    uvicorn.run("updream_task_client.app:create_app",factory=True,
        host=settings.task_client_bind_host,port=settings.task_client_bind_port,
        log_config=None,access_log=False)


if __name__=="__main__":run()
