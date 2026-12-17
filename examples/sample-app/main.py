from nexelpy import Nexelpy, View


app = Nexelpy(__file__, mountStatics=False)


@app.route("/")
async def home():
    x = View(__file__, title="Nexelpy Runtime Sample")
    x.h1("Nexelpy Runtime is running")
    x.p("Put your project in /app and configure nexelpy.toml.")
    return x.RESPONSE()
