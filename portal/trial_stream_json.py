"""Trial-only incremental fixture reader; memory is bounded by the largest object."""
import json
from django.core.serializers.json import Serializer
from django.core.serializers.python import Deserializer as PythonDeserializer


def objects(stream,chunk_size=1024*1024):
    decoder=json.JSONDecoder()
    buffer='';position=0;eof=False
    def more():
        nonlocal buffer,position,eof
        chunk=stream.read(chunk_size)
        if not chunk:eof=True
        buffer=buffer[position:]+chunk;position=0
    def token():
        nonlocal position
        while True:
            while position<len(buffer) and buffer[position].isspace():position+=1
            if position<len(buffer):return buffer[position]
            if eof:return ''
            more()
    if token()!='[':raise ValueError('Fixture must be a JSON array')
    position+=1
    if token()==']':position+=1
    else:
        while True:
            if token()!='{':raise ValueError('Expected a fixture object')
            while True:
                try:obj,end=decoder.raw_decode(buffer,position);break
                except json.JSONDecodeError:
                    if eof:raise ValueError('Incomplete or invalid fixture object') from None
                    more()
            position=end
            yield obj
            delimiter=token();position+=1
            if delimiter==']':break
            if delimiter!=',':raise ValueError('Expected comma or end of fixture')
    if token():raise ValueError('Unexpected data after fixture array')


class Deserializer(PythonDeserializer):
    def __init__(self,stream,**options):
        # loaddata opens binary files; decode incrementally, never read() all bytes.
        import io
        if not isinstance(stream,io.TextIOBase):stream=io.TextIOWrapper(stream,encoding='utf-8-sig')
        super().__init__(objects(stream),**options)
