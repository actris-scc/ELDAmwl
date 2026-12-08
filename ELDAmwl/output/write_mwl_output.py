# -*- coding: utf-8 -*-
"""Classes for writing multi-wavelength output to NetCDF
"""
from addict import Dict
from datetime import datetime
from ELDAmwl.bases.factory import BaseOperation
from ELDAmwl.bases.factory import BaseOperationFactory
from ELDAmwl.component.registry import registry
from ELDAmwl.output.mwl_file_structure import MWLFileStructure
from ELDAmwl.utils.constants import EBSC, VLDR
from ELDAmwl.utils.constants import ELDA_MWL_VERSION
from ELDAmwl.utils.constants import EXT
from ELDAmwl.utils.constants import HIGHRES
from ELDAmwl.utils.constants import LOWRES
from ELDAmwl.utils.constants import LR
from ELDAmwl.utils.constants import MWL
from ELDAmwl.utils.constants import RBSC
from ELDAmwl.utils.constants import RESOLUTIONS
from ELDAmwl.utils.path_utils import abs_file_path

import xarray as xr


class WriteMWLOutputDefault(BaseOperation):
    """
    """

    data_storage = None
    product_params = None
    out_filename = None
    data = None  # data of all elda_mwl groups
    meta_data = None  # meta_data of individual products

    def init(self):
        self.data = Dict()  # data of all elda_mwl groups
        self.meta_data = Dict()  # meta_data of individual products
        self.product_params = self.kwargs['product_params']
        self.out_filename = abs_file_path(self.cfg.PRODUCT_PATH, self.mwl_filename())

    def mwl_filename(self):
        header = self.data_storage.header

        template = '{stat_id}_{prod_type_id}_{prod_id}_{start}_{end}_{meas_id}_ELDAmwl_v{version}.nc'
        result = template.format(stat_id=header.attrs.station_ID,
                                 prod_type_id=str(MWL).zfill(3),
                                 prod_id=str(self.product_params.mwl_product_id).zfill(7),
                                 start=header.start_time.strftime('%Y%m%d%H%M'),
                                 end=header.end_time.strftime('%Y%m%d%H%M'),
                                 meas_id=header.attrs.measurement_ID,
                                 version=ELDA_MWL_VERSION,
                                 )
        return result

    def collect_header_info(self):
        for group in [MWLFileStructure.GENERAL, MWLFileStructure.META_DATA]:
            # create empty container for global attributes and variables
            header_data = Dict({'attrs': Dict(), 'data_vars': Dict()})
            # fill container with header information
            self.data_storage.header.to_ds_dict(header_data, group)

            self.data[group] = header_data

    def collect_meta_data(self):
        # read meta data of all products into meta_data
        failed_products = self.product_params.failed_products()
        for pid, param in self.product_params.product_list.items():
            if param not in failed_products:
                if param.calc_with_res(LOWRES):
                    prod = self.data_storage.product_common_smooth(pid, LOWRES)
                else:
                    prod = self.data_storage.product_common_smooth(pid, HIGHRES)

                # Todo Ina fix error
                prod.to_meta_ds_dict(self.meta_data)

    def write_groups(self):
        for group in MWLFileStructure.MAIN_GROUPS:
            # convert Dict into Dataset
            if group in self.data:
                ds = xr.Dataset(
                    data_vars=self.data[group].data_vars,
                    coords={},
                    attrs=self.data[group].attrs)
                # write attributes and variables into netCDF file
                ds.to_netcdf(
                    path=self.out_filename,
                    mode=MWLFileStructure.WRITE_MODE[group],
                    group=MWLFileStructure.GROUP_NAME[group],
                    format='NETCDF4')
                ds.close()

        for mwl_id, md in self.meta_data.items():
            ds = xr.Dataset(
                data_vars=md.data_vars,
                coords={},
                attrs=md.attrs)
            ds.to_netcdf(
                path=self.out_filename,
                mode='a',
                group='{}/{}'.format(
                    MWLFileStructure.GROUP_NAME[MWLFileStructure.META_DATA], mwl_id),
                format='NETCDF4')
            ds.close()

    def register_to_db(self):
        header = self.data_storage.header

        self.db_func.register_mwl_file_to_db(
            header.attrs.measurement_ID,
            self.product_params.mwl_product_id,
            self.data_storage.scc_version_id,
            datetime.now(),
            self.mwl_filename(),
        )

    def run(self):
        self.init()

        self.collect_header_info()
        self.collect_meta_data()

        for res in RESOLUTIONS:
            # all product types that are available for this resolution
            p_types = self.product_params.prod_types(res=res)

            if len(p_types) > 0:
                # collect all data with this resolution
                group_data = Dict({'attrs': Dict(), 'data_vars': Dict()})

                # todo cloudmask shall have common altitude, time and timebounds variables
                group_data.data_vars.cloud_mask = self.data_storage.clipped_cloud_mask(res)
                group_data.data_vars.vertical_res = self.data_storage.clipped_vertical_resolution(res)

                for ptype in p_types:
                    p_matrix = self.data_storage.product_matrix(ptype, res)
                    if p_matrix is not None:
                        var_name = MWLFileStructure.NC_VAR_NAMES[ptype]
                        group_data.data_vars[var_name] = p_matrix.data
                        group_data.data_vars[f'error_{var_name}'] = p_matrix.absolute_statistical_uncertainty
                        group_data.data_vars[f'{var_name}_meta_data'] = p_matrix.meta_data

                        for geo_var in ['station_altitude', 'station_latitude', 'station_longitude']:
                            if geo_var not in group_data.data_vars:
                                group_data.data_vars[geo_var] = p_matrix[geo_var]

                        if (ptype in MWLFileStructure.PRODUCTS_WITH_SYS_ERROR) and self.cfg.FILE_FORMAT_VERSION:
                            group_data.data_vars['positive_systematic_error_{}'.format(var_name)] = \
                                p_matrix.absolute_systematic_uncertainty_positive
                            group_data.data_vars['negative_systematic_error_{}'.format(var_name)] = \
                                p_matrix.absolute_systematic_uncertainty_negative

                self.data[MWLFileStructure.RES_GROUP[res]] = group_data

        self.write_groups()
        self.register_to_db()


class WriteMWLOutput(BaseOperationFactory):
    """
    Args:
        product_params: global MeasurementParams
    """

    name = 'WriteMWLOutput'

    def __call__(self, **kwargs):
        assert 'product_params' in kwargs
        res = super(WriteMWLOutput, self).__call__(**kwargs)
        return res

    def get_classname_from_db(self):
        """

        return: always 'DoPrepareSignals' .
        """
        return WriteMWLOutputDefault.__name__


registry.register_class(WriteMWLOutput,
                        WriteMWLOutputDefault.__name__,
                        WriteMWLOutputDefault)
