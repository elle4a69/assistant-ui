"""Small async-test bridge for environments without an async pytest plugin."""

import asyncio
import inspect


def pytest_pyfunc_call(pyfuncitem):
    test_function = pyfuncitem.obj
    if not inspect.iscoroutinefunction(test_function):
        return None
    fixture_arguments = {
        name: pyfuncitem.funcargs[name]
        for name in inspect.signature(test_function).parameters
    }
    asyncio.run(test_function(**fixture_arguments))
    return True
