"""Credence Subject Registry and Empirical Domain Expertise Engine."""

from credence.subjects.expertise import (
    DomainMetrics,
    compute_divergence_acceleration_dampening,
    compute_effective_weight,
    compute_subject_expertise,
    record_domain_evaluation,
    slash_domain_expertise,
)
from credence.subjects.registry import (
    SubjectDescriptor,
    SubjectRegistry,
    classify_subject,
    get_subject_registry,
)

__all__ = [
    "DomainMetrics",
    "SubjectDescriptor",
    "SubjectRegistry",
    "classify_subject",
    "compute_divergence_acceleration_dampening",
    "compute_effective_weight",
    "compute_subject_expertise",
    "get_subject_registry",
    "record_domain_evaluation",
    "slash_domain_expertise",
]
