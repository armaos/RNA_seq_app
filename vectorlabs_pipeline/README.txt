Vectorlabs Antibody Pipeline
=============================

Python implementation of the antibody chain identification pipeline.


Installation
------------

1. Make sure Python >= 3.10 and the external tools listed in
   requirements.txt are available (Trinity, RSEM, BLAST+, seqtk, bowtie2).

2. Install the pipeline:

       pip install .

   This registers the "vectorlabs" command.


Usage
-----

Full profile based run (filter, resample, iterate, coalesce):

    vectorlabs run-profile /path/to/sample/dir -p P1

Individual steps:

    vectorlabs filter-reads /path/to/sample/dir
    vectorlabs cut-fastq /path/to/sample/dir -d 25%
    vectorlabs iterate /path/to/sample/dir -n 3
    vectorlabs coalesce /path/to/results/dir -s SampleName
    vectorlabs run /path/to/sample/dir

Options:

    vectorlabs --help              Show all commands
    vectorlabs <command> --help    Show options for a command
    vectorlabs --verbose ...       Enable debug output
    vectorlabs --perl-compat ...   Reproduce original Perl output
    vectorlabs -c config.yaml ...  Use custom configuration file

Generate a default config file:

    vectorlabs init-config -o pipeline_config.yaml
