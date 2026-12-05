from workers import asgi, env

from game import application


def resources(request):
    async def query(sql, *params):
        statement = env.DB.prepare(sql)
        if params:
            statement = statement.bind(*params)
        result = await statement.all()
        return result.results

    return query, env.APP_KEY, env.ADMIN_PASSWORD


Default = asgi.entrypoint(application(resources))
