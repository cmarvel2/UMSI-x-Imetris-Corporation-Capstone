from umsi_x_imetris_corporation_capstone.common.edi_parser import ingest_edi_files
from umsi_x_imetris_corporation_capstone.edi_834_pipeline.validation_834 import validate_edi834

def run_edi834_pipeline(filepath_834):
    edi_834 = ingest_edi_files(filepath=filepath_834,validator=validate_edi834)