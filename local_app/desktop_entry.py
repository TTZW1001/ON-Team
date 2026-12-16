"""Frozen entry point. Configure all mutable paths before importing the adapter."""
import argparse
import os
from pathlib import Path

def main():
    import sys
    # Initialise NumPy's Windows DLLs before the HTTP/update threads exist.
    # Loading OpenBLAS for the first time in a background thread can deadlock
    # with Windows thread creation. Its work here needs no parallel BLAS.
    os.environ['OPENBLAS_NUM_THREADS']='1';os.environ['OMP_NUM_THREADS']='1'
    import numpy
    if sys.argv[1:]==['--check-public-converter']:
        import faulthandler
        faulthandler.dump_traceback_later(15)
        print('Loading public converter',flush=True)
        from nnnotes.musicdata import deckdata
        from nnnotes.formats import cri,acb
        from nnnotes.content import score
        faulthandler.cancel_dump_traceback_later()
        print('Public converter imports OK',flush=True)
        return
    if sys.argv[1:]==['--p5-auth-worker'] and os.environ.get('OURNOTES_EXPERIMENTAL')=='1':
        from p5.auth_owner import run
        raise SystemExit(run())
    if sys.argv[1:]==['--p5-sync-worker'] and os.environ.get('OURNOTES_EXPERIMENTAL')=='1':
        from p5.sync_worker import run
        raise SystemExit(run())
    parser=argparse.ArgumentParser()
    parser.add_argument("--home",required=True)
    parser.add_argument("--worker",required=True)
    parser.add_argument("--copy-library-from",type=Path)
    args=parser.parse_args()
    home=Path(args.home).resolve();home.mkdir(parents=True,exist_ok=True)
    os.environ["OURNOTES_BASELINE"]=str(home/"baseline")
    os.environ["OURNOTES_COMPUTE_LOCK"]=str(home/"compute.lock")
    from local_app.desktop import serve
    serve(home,Path(args.worker).resolve(),args.copy_library_from)

if __name__=="__main__":main()
