"""
SpectraSafe - Legacy Entry-Point Wrapper for Dataset Collection
Delegates to python/data_collector.py so existing invocations continue working.
"""

from python.data_collector import main


if __name__ == "__main__":
    main()
