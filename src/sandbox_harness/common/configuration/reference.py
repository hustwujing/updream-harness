"""Machine-readable configuration inventory used by docs and release review."""
from __future__ import annotations

from pydantic_core import PydanticUndefined


UNITS={"_milliseconds":"milliseconds","_seconds":"seconds","_minutes":"minutes",
       "_hours":"hours","_days":"days","_bytes":"bytes","_mb":"MiB",
       "_port":"TCP port","_percent":"percent"}


def inferred_purpose(name:str)->str:
    unit=next((value for suffix,value in UNITS.items() if name.endswith(suffix)),"configured value")
    subject=name
    for suffix in UNITS:
        if subject.endswith(suffix):subject=subject[:-len(suffix)];break
    return f"Controls {subject.replace('_',' ')}; the value is expressed as {unit}."


def model_configuration(model,*,env_prefix="SANDBOX_HARNESS_"):
    result=[]
    for name,field in model.model_fields.items():
        default=(None if field.default is PydanticUndefined else field.default)
        constraints={type(item).__name__:str(item) for item in field.metadata}
        result.append({"environment":env_prefix+name.upper(),"field":name,
            "type":str(field.annotation),"default":default,
            "purpose":field.description or inferred_purpose(name),
            "constraints":constraints})
    return result
