from __future__ import annotations

from math import isfinite
from typing import Any,Protocol


class ReferenceVideoDimensions(ValueError):
    """A public constraint receipt, with no file or request metadata."""
    code = "media_reference_video_dimensions_invalid"

    def __init__(self, index: int, width: int, height: int, *, min_pixels: int, max_pixels: int,
                 min_side: int, max_side: int, min_ratio: float, max_ratio: float):
        super().__init__(self.code)
        self.detail = dict(code=self.code, video_index=index, width=width, height=height,
                           min_pixels=min_pixels, max_pixels=max_pixels, min_side=min_side,
                           max_side=max_side, min_ratio=min_ratio, max_ratio=max_ratio)


class ReferenceVideoTooLong(ValueError):
    """Expose only measured limits to the sandbox, never the reference or request."""
    code = "media_reference_video_duration_exceeded"
    def __init__(self, seconds: float, maximum: int, *, aggregate: bool = False):
        if not isfinite(seconds) or not seconds > maximum > 0:
            raise ValueError("invalid_reference_duration")
        super().__init__(f"Reference videos may total at most {maximum} seconds" if aggregate
                         else f"Each reference video must be at most {maximum} seconds")
        self.detail = {"code": self.code,
                       "scope": "total" if aggregate else "single",
                       "actual_seconds": round(seconds, 3), "max_seconds": maximum}


class MediaProviderContract(Protocol):
    adapter:str
    kind:str
    def validate_spec(self,spec:object)->None:...
    def public(self,spec:object)->tuple[dict[str,Any],dict[str,Any]]:...
    def public_metadata(self,spec:object)->dict[str,Any]:...
    def availability(self,spec:object)->tuple[bool,str]:...
    def validate_shape(self,spec:object,parameters:dict[str,Any],mode:str)->None:...
    def validate(self,spec:object,parameters:dict[str,Any],mode:str,
                 references:list[dict[str,Any]])->None:...
    def provider_parameters(self,spec:object,parameters:dict[str,Any],mode:str)->dict[str,Any]:...


class MediaProviderContractRegistry:
    def __init__(self,contracts:list[MediaProviderContract]|tuple[MediaProviderContract,...]):
        values={contract.adapter:contract for contract in contracts}
        if len(values)!=len(contracts):raise ValueError("duplicate_media_provider_contract")
        self._values=values

    def resolve(self,adapter:str)->MediaProviderContract:
        try:return self._values[adapter]
        except KeyError:raise ValueError("media_provider_contract_not_registered:"+adapter) from None

    @property
    def adapters(self)->frozenset[str]:return frozenset(self._values)


def default_media_provider_contracts(*,ark_assets_configured:bool=True,
                                     tripo_configured:bool=True)->MediaProviderContractRegistry:
    from .ark import (ArkImageContract,ArkVideoContract)
    from .happywan import (HappyWanVideoContract)
    from .minimax import (MiniMaxAudioContract)
    from .pixverse import (PixVerseV7Contract)
    from .tripo import (TripoContract)
    return MediaProviderContractRegistry((ArkImageContract(),ArkVideoContract(ark_assets_configured),
        HappyWanVideoContract(),PixVerseV7Contract(),MiniMaxAudioContract(),TripoContract(tripo_configured)))
