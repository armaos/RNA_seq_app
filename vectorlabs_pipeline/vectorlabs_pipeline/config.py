"""Pipeline configuration management.

Handles YAML configuration files and provides typed access to settings.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Union

import yaml


@dataclass
class TrinityConfig:
    threads: int = 6
    max_memory: str = "50G"
    heap_space: str = "60G"
    extra_args: list[str] = field(default_factory=list)


@dataclass
class RSEMConfig:
    threads: int = 12
    extra_args: list[str] = field(default_factory=list)


@dataclass
class BLASTConfig:
    threads: int = 12
    max_hits: int = 200
    evalue: str = "1e-4"
    database: str = ""
    extra_args: list[str] = field(default_factory=list)


@dataclass
class SignalPeptideConfig:
    start_point: int = 18
    max_length: int = 30
    min_length: int = 16


@dataclass
class ProfileConfig:
    """Configuration for profile-based pipeline runs."""
    profile_file: str = "profiles.txt"
    default_profile: str = "P1"
    default_depth: str = "100000"
    default_iterations: int = 3


@dataclass
class PipelineConfig:
    trinity: TrinityConfig = field(default_factory=TrinityConfig)
    rsem: RSEMConfig = field(default_factory=RSEMConfig)
    blast: BLASTConfig = field(default_factory=BLASTConfig)
    signal_peptide: SignalPeptideConfig = field(default_factory=SignalPeptideConfig)
    profile: ProfileConfig = field(default_factory=ProfileConfig)

    sample_name_pattern: str = r"([pc]?Ab\d+)"
    default_expression: float = -1.0
    max_failed_commands: int = 5

    @classmethod
    def from_yaml(cls, path) -> "PipelineConfig":
        path = Path(path)
        with open(path, "r") as f:
            data = yaml.safe_load(f) or {}
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict) -> "PipelineConfig":
        config = cls()

        if "trinity" in data:
            t = data["trinity"]
            config.trinity = TrinityConfig(
                threads=t.get("threads", 6), max_memory=t.get("max_memory", "50G"),
                heap_space=t.get("heap_space", "60G"), extra_args=t.get("extra_args", []),
            )
        if "rsem" in data:
            r = data["rsem"]
            config.rsem = RSEMConfig(threads=r.get("threads", 12), extra_args=r.get("extra_args", []))
        if "blast" in data:
            b = data["blast"]
            config.blast = BLASTConfig(
                threads=b.get("threads", 12), max_hits=b.get("max_hits", 200),
                evalue=b.get("evalue", "1e-4"), database=b.get("database", ""),
                extra_args=b.get("extra_args", []),
            )
        if "signal_peptide" in data:
            sp = data["signal_peptide"]
            config.signal_peptide = SignalPeptideConfig(
                start_point=sp.get("start_point", 18), max_length=sp.get("max_length", 30),
                min_length=sp.get("min_length", 16),
            )
        if "profile" in data:
            p = data["profile"]
            config.profile = ProfileConfig(
                profile_file=p.get("profile_file", "profiles.txt"),
                default_profile=p.get("default_profile", "P1"),
                default_depth=p.get("default_depth", "100000"),
                default_iterations=p.get("default_iterations", 3),
            )

        config.sample_name_pattern = data.get("sample_name_pattern", r"([pc]?Ab\d+)")
        config.default_expression = data.get("default_expression", -1.0)
        config.max_failed_commands = data.get("max_failed_commands", 5)

        return config

    def to_dict(self) -> dict:
        return {
            "trinity": {
                "threads": self.trinity.threads, "max_memory": self.trinity.max_memory,
                "heap_space": self.trinity.heap_space, "extra_args": self.trinity.extra_args,
            },
            "rsem": {"threads": self.rsem.threads, "extra_args": self.rsem.extra_args},
            "blast": {
                "threads": self.blast.threads, "max_hits": self.blast.max_hits,
                "evalue": self.blast.evalue, "database": self.blast.database,
                "extra_args": self.blast.extra_args,
            },
            "signal_peptide": {
                "start_point": self.signal_peptide.start_point, "max_length": self.signal_peptide.max_length,
                "min_length": self.signal_peptide.min_length,
            },
            "profile": {
                "profile_file": self.profile.profile_file,
                "default_profile": self.profile.default_profile,
                "default_depth": self.profile.default_depth,
                "default_iterations": self.profile.default_iterations,
            },
            "sample_name_pattern": self.sample_name_pattern,
            "default_expression": self.default_expression,
            "max_failed_commands": self.max_failed_commands,
        }

    def to_yaml(self, path) -> None:
        path = Path(path)
        with open(path, "w") as f:
            yaml.dump(self.to_dict(), f, default_flow_style=False)


_default_config: Optional[PipelineConfig] = None


def get_config() -> PipelineConfig:
    global _default_config
    if _default_config is None:
        _default_config = PipelineConfig()
    return _default_config


def load_config(path) -> PipelineConfig:
    global _default_config
    _default_config = PipelineConfig.from_yaml(path)
    return _default_config
