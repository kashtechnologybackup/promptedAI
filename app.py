#!/usr/bin/env python3
"""Run the Flask website with ``python app.py``."""

from siteapp import create_app

app = create_app()


if __name__ == "__main__":
    app.run(port=app.config["PORT"])
