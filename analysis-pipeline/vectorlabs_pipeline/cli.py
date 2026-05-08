"""Command-line interface for the vectorlabs pipeline.

Provides commands for running the full pipeline or individual steps,
including profile-based runs with resampling and iteration support.
"""

import logging
import re
import sys
from pathlib import Path
from typing import Optional

import click

from .config import PipelineConfig, load_config
from .steps.id_chains import identify_chains
from .steps.summarise import ChainSummariser
from .steps.trinity import TrinityRunner
from .steps.rsem import RSEMRunner
from .steps.blast_filter import BLASTFilter
from .io.output_writer import ChainResultWriter
from .io.fasta import read_fasta
from .fastq_utils import find_fastq_pair


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def extract_sample_name(path: str, pattern: str = r"((?:[cp]?Ab|Pr)\d+)") -> str:
    """Extract sample name from path using regex pattern."""
    abs_path = str(Path(path).resolve())
    match = re.search(pattern, abs_path)
    if match:
        return match.group(1)
    return "Sample"


@click.group()
@click.version_option(version="0.1.0")
@click.option("--config", "-c", type=click.Path(exists=True), help="Path to YAML configuration file")
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose output")
@click.option("--perl-compat", is_flag=True, default=False,
              help="Reproduce Perl pipeline output exactly (including known bugs)")
@click.pass_context
def main(ctx, config, verbose, perl_compat):
    """Vectorlabs Antibody Pipeline - Python Implementation."""
    ctx.ensure_object(dict)
    if verbose:
        logging.getLogger().setLevel(logging.DEBUG)
    if config:
        ctx.obj["config"] = load_config(config)
    else:
        ctx.obj["config"] = PipelineConfig()
    ctx.obj["perl_compat"] = perl_compat


@main.command("id-chains")
@click.argument("fasta_file", type=click.Path(exists=True))
@click.option("--rsem-file", "-r", type=click.Path(exists=True), help="RSEM expression results file")
@click.option("--output", "-o", type=click.Path(), help="Output file (default: stdout)")
@click.option("--sample-name", "-s", help="Sample name for output (auto-detected if not provided)")
@click.pass_context
def id_chains(ctx, fasta_file, rsem_file, output, sample_name):
    """Identify antibody chains in a Trinity FASTA file."""
    perl_compat = ctx.obj.get("perl_compat", False)

    if not sample_name:
        sample_name = extract_sample_name(fasta_file)
        click.echo(f"Detected sample name: {sample_name}", err=True)

    work_dir = Path(fasta_file).parent
    chains = identify_chains(fasta_file, rsem_file, work_dir=work_dir,
                             perl_compat=perl_compat)
    click.echo(f"Identified {len(chains)} chains", err=True)

    if output:
        with ChainResultWriter(output, sample_name) as writer:
            writer.write_idchains_header()
            writer.write_chains_idchains(chains)
        click.echo(f"Results written to {output}", err=True)
    else:
        writer = ChainResultWriter(file_handle=sys.stdout, sample_name=sample_name)
        writer.write_idchains_header()
        writer.write_chains_idchains(chains)


@main.command()
@click.argument("chains_file", type=click.Path(exists=True))
@click.option("--output", "-o", type=click.Path(), help="Output file (default: stdout)")
@click.option("--sample-name", "-s", help="Sample name for output (auto-detected if not provided)")
@click.pass_context
def summarise(ctx, chains_file, output, sample_name):
    """Summarise and aggregate chain results."""
    if not sample_name:
        sample_name = extract_sample_name(chains_file)

    from .io.chain_reader import read_chains_file
    chains = read_chains_file(chains_file)
    click.echo(f"Loaded {len(chains)} chains", err=True)

    work_dir = Path(chains_file).parent
    summariser = ChainSummariser()
    rows = summariser.summarise(chains, sample_name)
    click.echo(f"Aggregated to {len(rows)} unique V-domains", err=True)

    summariser.write(rows, output, work_dir=work_dir)
    if output:
        click.echo(f"Results written to {output}", err=True)


@main.command("blast-filter")
@click.argument("fasta_file", type=click.Path(exists=True))
@click.option("--sample-name", "-s", help="Sample name (auto-detected if not provided)")
@click.pass_context
def blast_filter(ctx, fasta_file, sample_name):
    """Filter Trinity contigs using BLAST."""
    config = ctx.obj.get("config", PipelineConfig())
    perl_compat = ctx.obj.get("perl_compat", False)
    if not sample_name:
        sample_name = extract_sample_name(fasta_file)
    blast = BLASTFilter(config=config.blast)
    output_path = blast.run(fasta_file, sample_name, perl_compat=perl_compat)
    click.echo(f"Filtered FASTA written to: {output_path}", err=True)


@main.command()
@click.argument("directory", type=click.Path(exists=True))
@click.option("--threads", "-t", default=6, help="Number of threads (default: 6)")
@click.option("--output-dir", "-o", type=click.Path(), help="Output directory")
@click.option("--sample-name", "-s", help="Sample name (auto-detected if not provided)")
@click.option("--skip-trinity", is_flag=True, help="Skip Trinity assembly (use existing Trinity.fasta)")
@click.option("--skip-rsem", is_flag=True, help="Skip RSEM quantification")
@click.option("--skip-blast", is_flag=True, help="Skip BLAST filtering")
@click.pass_context
def run(ctx, directory, threads, output_dir, sample_name, skip_trinity, skip_rsem, skip_blast):
    """Run the full pipeline on a sample directory."""
    config = ctx.obj.get("config", PipelineConfig())
    perl_compat = ctx.obj.get("perl_compat", False)
    config.trinity.threads = threads
    config.rsem.threads = threads
    config.blast.threads = threads

    work_dir = Path(directory)
    out_dir = Path(output_dir) if output_dir else work_dir

    try:
        left_fastq, right_fastq = find_fastq_pair(work_dir)
    except FileNotFoundError as e:
        raise click.ClickException(str(e))

    if not sample_name:
        sample_name = extract_sample_name(str(work_dir))
        if sample_name == "Sample":
            sample_name = extract_sample_name(str(left_fastq.name))
    click.echo(f"Sample: {sample_name}", err=True)
    click.echo(f"FASTQ R1: {left_fastq}", err=True)
    click.echo(f"FASTQ R2: {right_fastq}", err=True)
    if perl_compat:
        click.echo("Mode: --perl-compat (reproducing Perl output exactly)", err=True)

    # Step 1: Trinity
    trinity_fasta = out_dir / f"{sample_name}_Trinity.fasta"
    if skip_trinity and trinity_fasta.exists():
        click.echo("Skipping Trinity (using existing output)", err=True)
    else:
        click.echo("Running Trinity assembly...", err=True)
        runner = TrinityRunner(config.trinity)
        trinity_output = runner.run(left_fastq, right_fastq)
        trinity_fasta.parent.mkdir(parents=True, exist_ok=True)
        import shutil
        shutil.copy(trinity_output, trinity_fasta)

    # Step 2: RSEM
    rsem_file = out_dir / f"{sample_name}_rsem.genes.results.txt"
    if skip_rsem:
        click.echo("Skipping RSEM", err=True)
        rsem_file = None
    elif rsem_file.exists():
        click.echo("Using existing RSEM results", err=True)
    else:
        click.echo("Running RSEM quantification...", err=True)
        rsem_runner = RSEMRunner(config.rsem)
        rsem_file = rsem_runner.run(
            trinity_fasta, left_fastq, right_fastq,
            sample_name, work_dir=out_dir,
        )

    # Step 3: BLAST filter
    filtered_fasta = out_dir / f"{sample_name}.BLSTfltd.Trinity.fasta"
    if skip_blast:
        click.echo("Skipping BLAST filter", err=True)
        filtered_fasta = trinity_fasta
    elif filtered_fasta.exists():
        click.echo("Using existing BLAST-filtered FASTA", err=True)
    else:
        click.echo("Running BLAST filtering...", err=True)
        blast = BLASTFilter(config=config.blast)
        filtered_fasta = blast.run(trinity_fasta, sample_name, perl_compat=perl_compat)

    # Step 4: Chain identification
    click.echo("Identifying chains...", err=True)
    chains = identify_chains(
        str(filtered_fasta),
        str(rsem_file) if rsem_file else None,
        work_dir=str(out_dir),
        perl_compat=perl_compat,
    )
    click.echo(f"Identified {len(chains)} chains", err=True)

    # Write intermediate results in idChains format (19 columns)
    results_file = out_dir / f"{sample_name}_Results.txt"
    with ChainResultWriter(str(results_file), sample_name) as writer:
        writer.write_idchains_header()
        writer.write_chains_idchains(chains)

    # Step 5: Summarization
    click.echo("Summarizing chains...", err=True)
    summariser = ChainSummariser()
    rows = summariser.summarise(chains, sample_name)

    summary_file = out_dir / f"{sample_name}_Chains.Summary.txt"
    summariser.write(rows, str(summary_file), work_dir=str(out_dir))

    click.echo(f"\nPipeline complete!", err=True)
    click.echo(f"  Trinity output: {trinity_fasta}", err=True)
    if rsem_file:
        click.echo(f"  RSEM results: {rsem_file}", err=True)
    click.echo(f"  Results file: {results_file}", err=True)
    click.echo(f"  Summary file: {summary_file}", err=True)


# ============================================================
# Part B: Profile & Iteration Infrastructure Commands
# ============================================================


@main.command("cut-fastq")
@click.argument("directory", type=click.Path(exists=True))
@click.option("--depth", "-d", default="100000", help="Target read depth (count or percentage like '25%%')")
@click.pass_context
def cut_fastq_cmd(ctx, directory, depth):
    """Resample FASTQ files to a target read depth."""
    from .steps.cut_fastq import cut_fastq
    result = cut_fastq(directory, depth)
    click.echo(f"Resampled FASTQs: {result}", err=True)


@main.command("filter-reads")
@click.argument("directory", type=click.Path(exists=True))
@click.pass_context
def filter_reads_cmd(ctx, directory):
    """Pre-filter reads using BLASTX against bait sequences."""
    from .steps.filter_reads import filter_reads
    config = ctx.obj.get("config", PipelineConfig())
    result = filter_reads(directory, config)
    click.echo(f"Filtered reads: {result}", err=True)


@main.command("iterate")
@click.argument("directory", type=click.Path(exists=True))
@click.option("--iterations", "-n", default=3, help="Number of iterations (default: 3)")
@click.option("--output-dir", "-o", type=click.Path(), help="Results output directory")
@click.pass_context
def iterate_cmd(ctx, directory, iterations, output_dir):
    """Run the pipeline iteratively (like shakeCan.pl)."""
    from .steps.iterate import iterate_pipeline
    perl_compat = ctx.obj.get("perl_compat", False)
    config = ctx.obj.get("config", PipelineConfig())
    result = iterate_pipeline(directory, iterations, output_dir,
                              config=config, perl_compat=perl_compat)
    click.echo(f"Iteration results: {result}", err=True)


@main.command("coalesce")
@click.argument("directory", type=click.Path(exists=True))
@click.option("--output", "-o", type=click.Path(), help="Output file (default: directory/UltimateSummary.txt)")
@click.pass_context
def coalesce_cmd(ctx, directory, output):
    """Merge results from multiple pipeline iterations."""
    from .steps.coalesce import coalesce_results
    perl_compat = ctx.obj.get("perl_compat", False)
    output_path = coalesce_results(directory, output=output, perl_compat=perl_compat)
    click.echo(f"Coalesced results written to {output_path}", err=True)


@main.command("run-profile")
@click.argument("directory", type=click.Path(exists=True))
@click.option("--profile", "-p", help="Profile name (default: uses default from profiles.txt)")
@click.option("--profile-file", type=click.Path(exists=True), help="Path to profiles.txt")
@click.pass_context
def run_profile_cmd(ctx, directory, profile, profile_file):
    """Run the full profile-based pipeline (filter, resample, iterate, coalesce)."""
    from .steps.profiles import load_profiles, get_default_profile, get_profile_bait_sequences
    from .steps.filter_reads import filter_reads
    from .steps.cut_fastq import cut_fastq
    from .steps.iterate import iterate_pipeline
    from .steps.coalesce import coalesce_results

    config = ctx.obj.get("config", PipelineConfig())
    perl_compat = ctx.obj.get("perl_compat", False)

    input_dir = Path(directory).resolve()
    sample_name = extract_sample_name(str(input_dir))

    # Load profiles
    if profile_file:
        profiles = load_profiles(profile_file)
    else:
        profiles = load_profiles()

    if not profile:
        profile = get_default_profile(profiles)
    click.echo(f"Using profile: {profile}", err=True)

    prof = profiles[profile]
    profile_dir = input_dir / profile
    results_dir = input_dir / "Results" / profile

    # Get profile-specific bait sequences and evalue
    profile_evalue, profile_baits = get_profile_bait_sequences(prof)

    # Create profile directory
    if profile_dir.exists():
        import shutil
        shutil.rmtree(profile_dir)
    profile_dir.mkdir(parents=True)

    # Symlink FASTQs
    for fq in input_dir.glob("*.fastq.gz"):
        (profile_dir / fq.name).symlink_to(fq)
    for fq in input_dir.glob("*.fq.gz"):
        (profile_dir / fq.name).symlink_to(fq)

    # Filter reads (with profile bait/evalue overrides)
    click.echo("Filtering reads...", err=True)
    filter_reads(str(profile_dir), config,
                 bait_sequences=profile_baits, evalue_override=profile_evalue)

    # Cut FASTQs to target depth
    click.echo(f"Resampling to depth: {prof['read_depth']}", err=True)
    cut_fastq(str(profile_dir), str(prof["read_depth"]))

    # Iterate pipeline
    click.echo(f"Running {prof['iterations']} iterations...", err=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    iterate_pipeline(str(profile_dir), prof["iterations"], str(results_dir),
                     config=config, perl_compat=perl_compat,
                     bait_sequences=profile_baits)

    # Coalesce results
    click.echo("Coalescing results...", err=True)
    ultimate_summary = results_dir / f"{sample_name}_UltimateSummary.txt"
    coalesce_results(str(results_dir), output=str(ultimate_summary), perl_compat=perl_compat)

    click.echo(f"\nProfile pipeline complete!", err=True)
    click.echo(f"  Profile: {profile}", err=True)
    click.echo(f"  Results: {results_dir}", err=True)
    click.echo(f"  Ultimate Summary: {ultimate_summary}", err=True)


@main.command("init-config")
@click.option("--output", "-o", default="pipeline_config.yaml", help="Output configuration file")
def init_config(output: str):
    """Generate a default configuration file."""
    config = PipelineConfig()
    config.to_yaml(output)
    click.echo(f"Configuration file written to: {output}")


if __name__ == "__main__":
    main()
