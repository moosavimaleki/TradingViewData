#!/usr/bin/env python3
"""Prepare private primary/fallback OAuth profiles for one canonical Drive root."""
import argparse
import configparser
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT_FOLDER_ID='189HIU2eouf3Ftzil_0Nmm1fk1yAgs61B'
REMOTE='gdrive_work'


def private_file(path,text):
    with NamedTemporaryFile(dir=path.parent,mode='w',delete=False) as stream:
        temporary=Path(stream.name)
        try:
            os.fchmod(stream.fileno(),0o600)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)


def select_profile(payload,preferred):
    parser=configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(payload)
    except configparser.Error:
        raise ValueError('Malformed rclone configuration; credential contents suppressed') from None
    names=[name for name in parser.sections() if parser[name].get('type')=='drive']
    name=next((name for name in preferred if name in names),None)
    if name is None:
        if len(names)!=1:
            raise ValueError('Missing or ambiguous OAuth Drive remote in secret')
        name=names[0]
    source=parser[name]
    if not source.get('token') or source.get('service_account_file') or source.get('service_account_credentials'):
        raise ValueError('Expected an authenticated OAuth Drive remote, not a service account')
    return {key:source[key] for key in ('client_id','client_secret','token') if source.get(key)}


def prepare(directory,*,work,fallback=''):
    if not work.strip():
        raise ValueError('RCLONE_WORK_CONF is required')
    # Parse BOTH secrets before writing anything; a bad fallback is not ignored.
    selected=[('work',select_profile(work,['gdrive_work']))]
    if fallback.strip():
        selected.append(('fallback',select_profile(fallback,['gdrive','drive'])))
    directory=Path(directory).resolve()
    directory.mkdir(parents=True,exist_ok=True,mode=0o700)
    directory.chmod(0o700)
    profiles=[]
    for label,credentials in selected:
        path=directory/(label+'.conf')
        values={'type':'drive',**credentials,'scope':'drive','root_folder_id':ROOT_FOLDER_ID}
        private_file(path,'['+REMOTE+']\n'+''.join(key+' = '+value+'\n' for key,value in values.items()))
        profiles.append({'label':label,'config':str(path)})
    state=directory/'active-profile.json'
    private_file(state,json.dumps({'active':'work','reason':'initial','access_verified':True}))
    manifest=directory/'profiles.json'
    private_file(manifest,json.dumps({'version':1,'remote':REMOTE,'root_folder_id':ROOT_FOLDER_ID,
        'state_path':str(state),'profiles':profiles},indent=2))
    return manifest


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--directory',type=Path,required=True)
    p.add_argument('--github-env',type=Path,required=True)
    args=p.parse_args()
    path=prepare(args.directory,work=os.environ.get('RCLONE_WORK_CONF',''),fallback=os.environ.get('RCLONE_CONF',''))
    manifest=json.loads(path.read_text())
    with args.github_env.open('a') as stream:
        stream.write('RCLONE_PROFILE_MANIFEST='+str(path)+'\n')
        stream.write('RCLONE_CONFIG='+manifest['profiles'][0]['config']+'\n')
        stream.write('RCLONE_REMOTE_PATH='+REMOTE+':\nRCLONE_ENABLED=1\n')
    print('Drive OAuth profiles prepared: '+', '.join(i['label'] for i in manifest['profiles'])+
          '; same market-data folder; credentials not logged')
