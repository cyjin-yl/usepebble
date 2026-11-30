"""Validation shared by the REST and MCP transports."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

Coordinate = Annotated[int, Field(strict=True, ge=0, le=32767)]
Delta = Annotated[int, Field(strict=True, ge=-32767, le=32767)]
Text = Annotated[str, Field(strict=True, min_length=1, max_length=1024)]
KeyName = Annotated[str, Field(strict=True, min_length=1, max_length=80)]
Slot = Annotated[int, Field(strict=True, ge=0, le=255)]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Tap(Input):
    action: Literal["tap_absolute"]
    x: Coordinate
    y: Coordinate


class Move(Input):
    action: Literal["move_relative"]
    dx: Delta
    dy: Delta


class TypeText(Input):
    action: Literal["type_text"]
    text: Text


class PressKey(Input):
    action: Literal["press_key"]
    key: KeyName


class StartPairing(Input):
    action: Literal["start_pairing"]


class ClearPairings(Input):
    action: Literal["clear_pairings"]


class SelectSlot(Input):
    action: Literal["select_slot"]
    slot: Slot


HIDAction = Annotated[Tap | Move | TypeText | PressKey, Field(discriminator="action")]
Action = Annotated[Tap | Move | TypeText | PressKey | StartPairing | ClearPairings | SelectSlot, Field(discriminator="action")]
ACTION_ADAPTER = TypeAdapter(Action)
