from workers import asgi, fetch

from config import Settings
from main import create_app, runtime
from services.worker import maintain, process_one


def cloud_runtime(env):
    return runtime(Settings(env), env.HYPERDRIVE, fetch)


ASGI = asgi.entrypoint(create_app(cloud_runtime=cloud_runtime))


class Default(ASGI):
    async def scheduled(self, controller, *_context):
        services = cloud_runtime(self.env)
        if controller.cron == "*/10 * * * *":
            await maintain(services)
            return
        # Bound the work per Cron invocation. PostgreSQL keeps the remainder.
        for _ in range(3):
            if not await process_one(services):
                break
