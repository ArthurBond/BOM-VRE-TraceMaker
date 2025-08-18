import os
import sys
from datetime import datetime
import pandas as pd
import numpy as np
import pvlib
from pvlib.pvsystem import PVSystem, SingleAxisTrackerMount, Array
from pvlib.location import Location
from pvlib.modelchain import ModelChain
from pvlib.temperature import TEMPERATURE_MODEL_PARAMETERS

def solar_trace(coords_dict,year_range,save_date,data_path):

    # get temp params assuming an open rack glass pv
    temperature_model_parameters = TEMPERATURE_MODEL_PARAMETERS['sapm']['open_rack_glass_glass']

    # load some module and inverter specifications
    sandia_modules = pvlib.pvsystem.retrieve_sam('SandiaMod')  # data from Sandia National Laboratories
    cec_inverters = pvlib.pvsystem.retrieve_sam('cecinverter') # data of inverters approved by CEC

    # pick a specific module, want to vaguely simulate module and inverter losses
    sandia_module = sandia_modules['SunPower_128_Cell_Module___2009_'] # Sunpower holds significant market share in Australia (for rooftop)
    cec_inverter = cec_inverters['ABB__UNO_DM_6_0_TL_PLUS_US_SZM_RA__240V_'] # The largest 240 V string inverter was chosen; ABB used in Australia

    # other modules or inverters can be chosen, but for traces, an indication of module and dc ac inverter losses is good enough
    (start,end) = year_range
    for region in coords_dict.keys():
        dni = pd.read_csv(data_path + f"historical/{region}_rsdsdir_{start}_{end}.csv",index_col='time',parse_dates=True)
        dhi = pd.read_csv(data_path + f"historical/{region}_rsdsdif_{start}_{end}.csv",index_col='time',parse_dates=True)
        tas = pd.read_csv(data_path + f"historical/{region}_tas_{start}_{end}.csv",index_col='time',parse_dates=True)
        uas = pd.read_csv(data_path + f"historical/{region}_uas_{start}_{end}.csv",index_col='time',parse_dates=True)
        vas = pd.read_csv(data_path + f"historical/{region}_vas_{start}_{end}.csv",index_col='time',parse_dates=True)

        # find location of system
        # fix this step - timezone could be different
        location = Location(latitude=coords_dict[region]['latitude'], 
                            longitude=coords_dict[region]['longitude'],
                            tz="Australia/Perth")

        #!!! BACKUP !!!#
        # create fixed system with a winter bias
        # system = PVSystem(surface_tilt=coords_dict[region]['lat']+10, surface_azimuth=0) # PV tilted at latitude plus 10 to get the summer bias, and facing North
        #                 module_parameters=sandia_module,
        #                 inverter_parameters=cec_inverter,
        #                 temperature_model_parameters=temperature_model_parameters)
        # should add the option for FFP or fixed flat plate which is a fixed system
        
        # ideally want to use single axis tracking, as below

        # use default tracking mount orientation since it is Southern hemisphere
        # if not specfieid default is fixed mount; 
        # can find maximum yield by looking at ax_tilt values near the latitude
        # applying a winter bias normally gives a higher yield
        tracking_mount = SingleAxisTrackerMount(axis_tilt=coords_dict[region]['latitude']+10,axis_azimuth=0,racking_model="freestanding") # don't apply any bias coords_dict[region]['lat']
        # use default params, won't be maximum yield, but it's close enough
        # could optimise for max yield, but the weather is the most important factor here.

        # assume just one array of one module for now for comparison
        array_one = Array(mount=tracking_mount, 
                        module=sandia_module,
                        module_parameters=sandia_module,
                        temperature_model_parameters=temperature_model_parameters)

        # use the SAT system
        system_tracking = PVSystem(arrays=[array_one],
                                inverter=cec_inverter,
                                inverter_parameters=cec_inverter)
        
        ### build model chain
        mc = ModelChain(system=system_tracking,location=location)

        dni['fy'] = dni.index.to_period('Y-JUN').year

        # loop through ref years
        for y in range(start+1,end):
        
            # use the zenith angle to calculate global irradiance on a flat plane (global horizontal irradiance)
            solpos = pvlib.solarposition.get_solarposition(dni.loc[dni.fy==y].index, coords_dict[region]['latitude'], coords_dict[region]['longitude'])

            idx = dni.loc[dni.fy==y].index

            # load weather data
            weather = pd.DataFrame(
                index=idx,
                data={
                    'dni' : dni.loc[idx[0]:idx[-1],dni.columns[-1]].values,
                    'dhi' : dhi.loc[idx[0]:idx[-1],dhi.columns[-1]].values,
                    'ghi' : dni.loc[idx[0]:idx[-1],dni.columns[-1]].values*np.cos(np.deg2rad(solpos.apparent_zenith)) + dhi.loc[idx[0]:idx[-1],dhi.columns[-1]].values, # apparent zenith takes into account refraction / bending as it travels through atmosphere
                    'temp_air'   : tas.loc[idx[0]:idx[-1],tas.columns[-1]].values - 273.15, # convert to celsius
                    'wind_speed' : np.sqrt(uas.loc[idx[0]:idx[-1],uas.columns[-1]].values**2 + vas.loc[idx[0]:idx[-1],vas.columns[-1]].values**2)
                })
            
            weather.clip(lower=0)
            
            # run results with weather
            mc.run_model(weather)

            # non-urgent bug
            # returns nan values for night values but this does not affect the traces

            # convert to trace format
            df = pd.DataFrame(index = weather.index, data = {
                'solar_output_mw_ac' : mc.results.ac.values*(1-0.029) # account for auxiliary losses here
            })
            df = df.clip(lower=0)

            # add year month day and period
            df['Year']  = df.index.year
            df['Month'] = df.index.month
            df['Day']   = df.index.day
            df['Period'] = ((df.index.hour * 2) + (df.index.minute // 30)) + 1

            # divide by max output to normalise > change normalisation or scaling method if needed
            trace_df = df.pivot(index =['Year','Month','Day'],columns='Period',values='solar_output_mw_ac').fillna(0)  # / df.solar_output_mw_ac.values.max()

            # needs to be normalised!!!
            # trace_df.to_csv(f"../traces/solar/{region}_solar_trace_RefYear{y}.csv")

            norm_df_values = trace_df[trace_df.columns[3:]].values / trace_df[trace_df.columns[3:]].max().max()
            norm_df = trace_df.copy()
            norm_df.loc[:,norm_df.columns[3:]] = norm_df_values

            norm_df.to_csv(f"../Traces_{save_date}/solar/{region}_SAT_RefYear{y}.csv")

            # possibly should be normalised by peak at operating temperature because that is what the plant will be scaled by in PLEXOS
            # normalised to 1 since solar farms are designed to meet their rated peak power output 