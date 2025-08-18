import pandas as pd
import os
from solar_traces import solar_trace
from wind_traces import wind_trace
import warnings

# Suppress only the specific "dropping timezone" warning
warnings.filterwarnings(
    "ignore",
    message=".*drop timezone information.*",
    category=UserWarning
)

vreVarsList = ['rsdsdir','rsdsdif','uas','vas','ua150m','va150m','tas','ps','z0']

# merge to data to one historical year
def concat_years(vreVars,regions,start,end,save_path):
 
   for var in vreVars:

        # loop through regions

        for region in regions:

            # historical dfs

            dfs = []
            for y in range(start,end):
                df = pd.read_csv(save_path + f"30min/{region}/{region}_{var}_{y}_30min.csv")
                df.set_index('time',inplace=True)
                x = df[df.columns[-1]]
                dfs.append(x)

            sr = pd.concat(dfs)
            # fix datetime offset / can set utc to True and then localise later
            # df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True)
            # df["timestamp"] = df["timestamp"].dt.tz_convert("Australia/Sydney")

            sr.index = pd.to_datetime(sr.index,utc=True).tz_convert("Australia/Perth")
            sr.name = var
            sr.to_csv(save_path + f"historical/{region}_{var}_{start}_{end}.csv")

if __name__=="__main__":
    input_path ="../Trace Data Download/input/NWIS_extra/"
    data_path="../Trace Data Download/data/"
    coord_fn="coordinates.csv"
    vars_fn="variables.csv"
    timestamp_str = '180820251747'

    # # Get current timestamp
    # ts = pd.Timestamp.now()
    # # Format to ddmmyyyyHHMM
    # timestamp_str = ts.strftime("%d%m%Y%H%M")

    # new_traces = [f"Traces_{timestamp_str}",
    #         f"Traces_{timestamp_str}/solar",f"Traces_{timestamp_str}/wind"]

    # # Make file structure
    # for data_fn in new_traces:
    #     try:
    #         os.mkdir(data_fn)
    #     except FileExistsError:
    #         print(f"{data_fn} already exists...")

    # test_path ="./input/NWIS/"

    coords_df = pd.read_csv(input_path+coord_fn,index_col=0)

    # # # get solar and wind regions
    # solar_regions = coords_df['Gudai-Darri_Solar_Farm'].index.to_list()
    # wind_regions  = coords_df[coords_df['wind'] ==True].index.to_list()

    # solarVars = ['rsdsdir','rsdsdif','uas','vas','tas']
    # windVars = ['uas','vas','ua150m','va150m','tas','ps']

    # print("Preparing Data...")
    # concat_years(solarVars,['Gudai-Darri_Solar_Farm'],2010,2025,data_path)
    # # this should check for duplicates so you don't concat twice
    # concat_years(windVars,wind_regions,2010,2025,data_path)

    # print(coords_df)

    # solar_df = coords_df.loc['Gudai-Darri_Solar_Farm']
    # solar_dict = solar_df.T.to_dict()
    # wind_df = coords_df[coords_df['wind']==True]
    # wind_dict = wind_df.T.to_dict()

    # # # create solar traces
    print("Creating Solar Traces...")
    solar_trace(coords_df.T.to_dict(),(2010,2025),timestamp_str,data_path)

    # # create wind traces
    # print("Creating Wind Traces...")
    # wind_trace(wind_dict,(2010,2025),timestamp_str,data_path)

    print("Finished")