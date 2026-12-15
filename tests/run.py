"""All tests, or those of one module: devenv/bin/testpy tests/run.py [test_content]"""

import os
import sys
import unittest
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))

if __name__ == "__main__":
	warnings.simplefilter("ignore")
	sys.path.insert(0, HERE)
	names = sys.argv[1:] or ["discover", "-s", HERE, "-t", HERE]
	unittest.main(module=None, argv=["tests", *names], warnings="ignore")
