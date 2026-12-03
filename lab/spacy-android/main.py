"""Minimal visible probe for the spaCy Android build.

This is not a Jarvis UI. It displays the spaCy version and a tokenization
result, then keeps the Python thread alive so p4a does not call exit() while
Android's UI threads are still running.
"""

import time
import traceback


def show_result(message):
    try:
        from android import mActivity
        from android.runnable import run_on_ui_thread
        from jnius import autoclass

        TextView = autoclass("android.widget.TextView")
        Color = autoclass("android.graphics.Color")
        JavaString = autoclass("java.lang.String")

        @run_on_ui_thread
        def _show():
            view = TextView(mActivity)
            # pyjnius 1.7 method resolution does not accept a Python str
            # directly for a CharSequence parameter. Pass a Java String.
            view.setText(JavaString(message))
            view.setTextSize(18.0)
            view.setTextColor(Color.BLACK)
            view.setBackgroundColor(Color.WHITE)
            view.setPadding(32, 32, 32, 32)
            mActivity.setContentView(view)
            mActivity.setTitle(JavaString("spaCy probe: OK"))

        _show()
    except Exception:
        traceback.print_exc()


def main():
    try:
        import spacy

        nlp = spacy.blank("fr")
        doc = nlp("Bonjour, ceci est un test.")
        tokens = [(token.text, token.pos_) for token in doc]
        message = "spaCy {} OK\n\n{}".format(spacy.__version__, tokens)
    except Exception:
        message = "spaCy probe FAILED\n\n" + traceback.format_exc()
        traceback.print_exc()

    print(message)
    show_result(message)

    # Keep the process alive: p4a's start.c calls exit() when main returns,
    # which can abort while Android HWUI threads are still active.
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
