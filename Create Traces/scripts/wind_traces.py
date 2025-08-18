import os
import sys
from datetime import datetime
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt

from windpowerlib import ModelChain, WindTurbine, create_power_curve
from windpowerlib import data as wt

def wind_trace(coords_dict,year_range,save_date,data_path):

    iec_curve_1 = pd.read_csv("./turbine_power_curves/IEC_Class1_Normalized_Industry_Composite.csv")
    iec_curve_2 = pd.read_csv("./turbine_power_curves/IEC_Class2_Normalized_Industry_Composite.csv")
    iec_curve_3 = pd.read_csv("./turbine_power_curves/IEC_Class3_Normalized_Industry_Composite.csv")

    hub_height = 150  # 150 m
    nom_cap_pw = 6e6  # 6 MW
    # cut_out_pw = 6e6  # 6 MW

    # use normalised values so that traces don't have to be rescaled
    class_1_turbine_6_mw = {'nominal_power': nom_cap_pw,  # in W
                                    'hub_height': hub_height,  # in m
                                    'power_curve': pd.DataFrame(
                                        data={'value': iec_curve_1['Power [-]'].values,  # in W
                                                'wind_speed': iec_curve_1['Wind Speed [m/s]'].values  # in m/s
                                    }  ) }
            
    class_2_turbine_6_mw = {'nominal_power': nom_cap_pw,  # in W
                            'hub_height': hub_height,  # in m
                            'power_curve': pd.DataFrame(
                                data={'value': iec_curve_2['Power [-]'].values,  # in W
                                        'wind_speed': iec_curve_2['Wind Speed [m/s]'].values  # in m/s
                            }  ) }

    class_3_turbine_6_mw = {'nominal_power': nom_cap_pw,  # in W
                            'hub_height': hub_height,  # in m
                            'power_curve': pd.DataFrame(
                                data={'value': iec_curve_3['Power [-]'].values,  # in W
                                        'wind_speed': iec_curve_3['Wind Speed [m/s]'].values  # in m/s
                            }  ) }

    c1_turbine = WindTurbine(**class_1_turbine_6_mw) # mostly c2 and c3 used
    c2_turbine = WindTurbine(**class_2_turbine_6_mw)
    c3_turbine = WindTurbine(**class_3_turbine_6_mw)

    # own specifications for ModelChain setup
    modelchain_data = {
        'wind_speed_model': 'logarithmic',      # 'logarithmic' (default),
                                                # 'hellman' or
                                                # 'interpolation_extrapolation'
        'density_model': 'barometric',          # 'barometric' (default), 'ideal_gas'
                                                #  or 'interpolation_extrapolation'
        'temperature_model': 'linear_gradient', # 'linear_gradient' (def.) or
                                                # 'interpolation_extrapolation'
        'power_output_model':
                        'power_curve',          # 'power_curve' (default) 
        'density_correction': True,             # False (default) or True
        'obstacle_height': 0,                   # default: 0
        'hellman_exp': None}                    # None (default) or None

    (start,end) = year_range
    for region in coords_dict.keys():

        ps = pd.read_csv(data_path + f"historical/{region}_ps_{start}_{end}.csv")
        tas = pd.read_csv(data_path + f"historical/{region}_tas_{start}_{end}.csv")
        # turbines can rotate 360 deg to face the wind so no need to check direction
        uas = pd.read_csv(data_path + f"historical/{region}_uas_{start}_{end}.csv")
        vas = pd.read_csv(data_path + f"historical/{region}_vas_{start}_{end}.csv")
        # magnitude calculated below in weather table
        ua150m = pd.read_csv(data_path + f"historical/{region}_ua150m_{start}_{end}.csv")
        va150m = pd.read_csv(data_path + f"historical/{region}_va150m_{start}_{end}.csv")
        # z0
        z0 = pd.read_csv(data_path + f"mon/{region}/{region}_z0_2024_mon.csv") # fix this too

        # print(tas)
        # print(ps)

        # can use ideal gas if ta50m is downloaded
        # but barometric is similar enough
        header = [np.array(['temperature', 
                            'wind_speed','wind_speed',
                            'pressure','roughness_length']),
                np.array([2,10,150,0,0])] # temp, wind heights, etc
        
        # create multi-level dataframe
        weather = pd.DataFrame(
            np.array([tas[tas.columns[-1]].values, # model uses temp in K so don't convert to C
                    np.sqrt(uas[uas.columns[-1]].values**2 + vas[vas.columns[-1]].values**2),
                    np.sqrt(ua150m[ua150m.columns[-1]].values**2 + va150m[va150m.columns[-1]].values**2),
                    ps[ps.columns[-1]].values,
                    z0['z0'].values[0] * np.ones(tas.shape[0]) # surface_roughness
                    ]).T, # transpose all weather elements
            index = pd.to_datetime(tas.time.values),
            columns = header
        )
        weather.columns.names = ['variable_name', 'height']
        weather['fy'] = weather.index.to_period('Y-JUN').year

        for y in range(start+1,end):

            fyweather = weather.loc[weather.fy==y].copy()

            # get annual average wind speed at hub height of 150m
            annual_wind_avg = fyweather.wind_speed.loc[:,150].mean()
            windiness = ''

            if annual_wind_avg > 10: # very windy, use IEC Class I
                mc = ModelChain(c1_turbine, **modelchain_data).run_model(fyweather)
                windiness = 'WH'
            elif annual_wind_avg > 8.49: # somewhat windy, use IEC Class II
                mc = ModelChain(c2_turbine, **modelchain_data).run_model(fyweather)
                windiness = 'WM'
            else: # not very windy, use IEC Class III
                print(f"Class 3 Turbine Used In FY{y} for {region}!")
                # should be if > 7.5 but there are no Class IV power curves
                mc = ModelChain(c3_turbine, **modelchain_data).run_model(fyweather)
                windiness = 'WL'

            # gather output
            output = mc.power_output
            output.index.name='time'

            df = pd.DataFrame(output)

            df['Year']  = df.index.year
            df['Month'] = df.index.month
            df['Day']   = df.index.day
            df['Period'] = ((df.index.hour * 2) + (df.index.minute // 30)) + 1

            trace_df = df.pivot(index =['Year','Month','Day'],columns='Period',values='feedin_power_plant').fillna(0)

            trace_df.to_csv(f"../Traces_{save_date}/wind/{region}_{windiness}_RefYear{y}.csv")

            # print(weather)