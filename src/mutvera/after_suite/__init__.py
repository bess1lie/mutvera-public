"""Bundled regression suite for a selected after-copy.

This suite is not collected by the default root pytest run. It is executed
only by ``proofix prove`` as the default P4 check when ``--suite`` is not
supplied, and only against the selected after-copy. It never reads the
original repository. Its configuration comes from the internally generated
``PROOFIX_CONFIG_JSON`` environment variable.
"""
