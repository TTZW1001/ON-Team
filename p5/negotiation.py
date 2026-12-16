"""Bounded, public-method negotiation adapted from OtoNote (MIT).

Source: stonesver/otonote@6140b80cb515c518a754b29ee79ae90400113bb5,
tools/growth_login.py GameClient._public_rpc; global_game_config.py.
This prototype only injects offline transports. Negotiation is not schema proof.
"""
import re

class UpgradeRequired(ValueError):
    def __init__(self,version):self.version=version

def valid_version(value):
    return isinstance(value,str) and len(value)<=32 and re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,4}',value) is not None

class Negotiation:
    def __init__(self,version,transport):
        if not valid_version(version):raise ValueError('客户端版本格式无效')
        self.version=version;self.transport=transport;self.authentication_started=False;self.calls=[]
    def public(self,method):
        if self.authentication_started or method not in ('GetServerList','Version'):raise ValueError('仅允许认证前公开版本协商')
        for attempt in range(2):
            self.calls.append({'method':method,'version':self.version})
            try:return self.transport(method,self.version)
            except UpgradeRequired as e:
                if attempt or not valid_version(e.version) or e.version==self.version:raise ValueError('版本协商未完成，禁止进入认证') from None
                self.version=e.version
