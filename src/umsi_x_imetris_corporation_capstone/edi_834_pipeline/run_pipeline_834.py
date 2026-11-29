from umsi_x_imetris_corporation_capstone.common.edi_parser import ingest_edi_files
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.transformations_834 import (
    transform_edi834_files,
)
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import (
    validate_edi834,
)


def run_edi834_pipeline(filepath_834):
    returned_filepath, edi_834_dict = ingest_edi_files(
        filepath=filepath_834, validator=validate_edi834
    )

    if returned_filepath is not None and edi_834_dict is not None:
        transform_edi834_files(returned_filepath, edi_834_dict)
