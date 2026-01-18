#!/usr/bin/env python3
"""
Himawari AHI Satellite Data Processor - ADVANCED RGB GENERATOR
USING SATPY FOR COMPOSITES WHERE AVAILABLE
"""

import sys
import os
import re
from pathlib import Path
from datetime import datetime
import glob
import json
import numpy as np

# Try to import Satpy for advanced compositing
try:
    import xarray as xr
    import dask.array as da
    from satpy import Scene
    from satpy.composites.core import GenericCompositor
    from satpy.composites.arithmetic import DifferenceCompositor
    from satpy.writers import to_image
    from pyresample.geometry import AreaDefinition
    SATPY_AVAILABLE = True
except ImportError as e:
    print(f"[!] WARNING: Satpy imports failed: {e}")
    print("[!] Using custom compositing only.")
    print("[!] Install with: pip install satpy xarray dask pyresample")
    SATPY_AVAILABLE = False

try:
    import rasterio
    from rasterio.windows import Window
    from rasterio.enums import Resampling
    RASTERIO_AVAILABLE = True
except ImportError:
    print("[!] ERROR: Install rasterio: pip install rasterio")
    RASTERIO_AVAILABLE = False

# ============================================================================
# ADVANCED RGB PRODUCT DEFINITIONS
# Now with SATPY flag to indicate which ones should use Satpy
# ============================================================================

PRODUCTS = {
    "natural": {
        "name": "Natural Color",
        "bands": ["B05", "B04", "B01"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"band": "B05", "min": 0.0, "max": 100.0, "gamma": 1.0, "type": "reflectance"},
            "G": {"band": "B04", "min": 0.0, "max": 100.0, "gamma": 1.0, "type": "reflectance"},
            "B": {"band": "B03", "min": 0.0, "max": 100.0, "gamma": 1.0, "type": "reflectance"}
        },
        "use_satpy": False,  # Keep as is - you said it's good enough
        "description": "Standard daytime Earth view; differentiates snow (cyan) from clouds (white)."
    },
    
    "Geo": {
        "name": "Geo Color",
        "bands": ["B03", "B02", "B01"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"band": "B03", "min": 0.0, "max": 200.0, "gamma": 0.8, "type": "reflectance"},
            "G": {"band": "B02", "min": 0.0, "max": 200.0, "gamma": 0.8, "type": "reflectance"},
            "B": {"band": "B01", "min": 0.0, "max": 200.0, "gamma": 0.8, "type": "reflectance"}
        },
        "use_satpy": False,  # Keep as is - you said it's good enough
        "description": "True color approximation using visible bands."
    },
    
    "sandwich": {
        "name": "Sandwich Product",
        "bands": ["B13", "B02"],
        "channels": ["R", "G", "B"],
        "blend_mode": "multiply",
        "ir_band": {
            "band": "B13", 
            "min": 195,
            "max": 245,
            "gamma": 1.0, 
            "type": "temperature"
        },
        "vis_band": {
            "band": "B02", 
            "min": 0.0, 
            "max": 1.0, 
            "gamma": 2.2,
            "type": "reflectance"
        },
        "opacity": 0.6,
        "use_satpy": True if SATPY_AVAILABLE else False,  # Use Satpy if available
    },
    
    "airmass": {
        "name": "Air Mass RGB",
        "bands": ["B08", "B10", "B12", "B13"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"operation": "diff", "bands": ["B08", "B10"], "min": -25.0, "max": 0.0, "gamma": 1.0, "type": "temperature_diff"},
            "G": {"operation": "diff", "bands": ["B12", "B13"], "min": -40.0, "max": 5.0, "gamma": 1.0, "type": "temperature_diff"},
            "B": {"band": "B08", "min": 208.0, "max": 243.0, "gamma": 1.0, "type": "temperature"}
        },
        "use_satpy": True if SATPY_AVAILABLE else False,  # Use Satpy
        "description": "Jet stream positioning, tropopause folding, and high-altitude moisture."
    },
    
    "dust": {
        "name": "Dust RGB",
        "bands": ["B11", "B13", "B15"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"operation": "diff", "bands": ["B15", "B13"], "min": -4.0, "max": 2.0, "gamma": 1.0, "type": "temperature_diff"},
            "G": {"operation": "diff", "bands": ["B13", "B11"], "min": 0.0, "max": 15.0, "gamma": 1.0, "type": "temperature_diff"},
            "B": {"band": "B13", "min": 261.0, "max": 289.0, "gamma": 1.0, "type": "temperature"}
        },
        "use_satpy": True if SATPY_AVAILABLE else False,  # Use Satpy
        "description": "Tracking Saharan/desert dust (magenta) and volcanic ash."
    },
    
    "day_convection": {
        "name": "Day Convection RGB",
        "bands": ["B02", "B05", "B07", "B13"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"operation": "diff", "bands": ["B13", "B07"], "min": -35.0, "max": 5.0, "gamma": 1.0, "type": "temperature_diff"},
            "G": {"operation": "diff", "bands": ["B02", "B05"], "min": -0.75, "max": 0.25, "gamma": 1.0, "type": "reflectance_diff"},
            "B": {"operation": "diff", "bands": ["B02", "B13"], "min": -0.75, "max": 0.25, "gamma": 1.0, "type": "mixed_diff"}
        },
        "use_satpy": True if SATPY_AVAILABLE else False,  # Use Satpy
        "description": "Identifying intense storm updrafts and small ice crystals at cloud tops."
    },
    
    "fire": {
        "name": "Fire Temperature RGB",
        "bands": ["B07", "B06", "B05"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"band": "B07", "min": 273.0, "max": 400.0, "gamma": 0.8, "type": "temperature"},
            "G": {"band": "B06", "min": 273.0, "max": 330.0, "gamma": 0.8, "type": "temperature"},
            "B": {"band": "B05", "min": 273.0, "max": 310.0, "gamma": 0.8, "type": "temperature"}
        },
        "use_satpy": True if SATPY_AVAILABLE else False,  # Use Satpy
        "description": "Spotting wildfire 'hot spots'; higher fire intensity appears whiter/brighter."
    },
    
    "night_microphysics": {
        "name": "Night Microphysics RGB",
        "bands": ["B07", "B13", "B15"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"operation": "diff", "bands": ["B15", "B13"], "min": -6.7, "max": 2.6, "gamma": 1.0, "type": "temperature_diff"},
            "G": {"operation": "diff", "bands": ["B13", "B07"], "min": 0.0, "max": 10.0, "gamma": 1.0, "type": "temperature_diff"},
            "B": {"band": "B13", "min": 243.0, "max": 293.0, "gamma": 1.0, "type": "temperature"}
        },
        "use_satpy": True if SATPY_AVAILABLE else False,  # Use Satpy
        "description": "Differentiating low-level fog (aqua/teal) from higher clouds at night."
    },
    
    "cloud_phase": {
        "name": "Cloud Phase RGB",
        "bands": ["B02", "B05", "B13"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"band": "B13", "min": 208.0, "max": 243.0, "gamma": 1.0, "type": "temperature"},
            "G": {"band": "B02", "min": 0.0, "max": 100.0, "gamma": 1.0, "type": "reflectance"},
            "B": {"band": "B05", "min": 0.0, "max": 70.0, "gamma": 1.0, "type": "reflectance"}
        },
        "use_satpy": True if SATPY_AVAILABLE else False,  # Use Satpy
        "description": "Differentiating ice clouds (blue/cyan) from liquid water clouds (green/yellow)."
    },
    
    "true": {
        "name": "True Color",
        "bands": ["B03", "B02", "B01"],
        "channels": ["R", "G", "B"],
        "formula": {
            "R": {"band": "B03", "min": 0.0, "max": 100.0, "gamma": 1.0, "type": "reflectance"},
            "G": {"band": "B02", "min": 0.0, "max": 100.0, "gamma": 1.0, "type": "reflectance"},
            "B": {"band": "B01", "min": 0.0, "max": 100.0, "gamma": 1.0, "type": "reflectance"}
        },
        "use_satpy": False,  # Keep as is - you said it's good enough
        "description": "True color approximation using visible bands."
    }
}

# Band wavelength reference (µm) for Satpy
BAND_WAVELENGTHS = {
    "B01": 0.47,  # Blue
    "B02": 0.64,  # Red Visible (High resolution)
    "B03": 0.86,  # Near-IR "Veggie"
    "B05": 1.6,   # Snow/Ice
    "B06": 2.2,   # SWIR
    "B07": 3.9,   # Shortwave IR (Fire detection)
    "B08": 6.2,   # Water vapor
    "B10": 7.3,   # Water vapor
    "B11": 8.6,   # Water vapor
    "B12": 9.6,   # Ozone
    "B13": 10.3,  # Clean IR (Cloud-top temp)
    "B15": 12.3   # Dirty IR
}

# Map from your band names to Satpy wavelength names
SATPY_BAND_MAP = {
    "B01": 0.47,
    "B02": 0.64,
    "B03": 0.86,
    "B05": 1.6,
    "B06": 2.2,
    "B07": 3.9,
    "B08": 6.2,
    "B10": 7.3,
    "B11": 8.6,
    "B12": 9.6,
    "B13": 10.3,
    "B15": 12.3
}

# Map from product keys to Satpy composite names
SATPY_COMPOSITE_MAP = {
    "airmass": "airmass",
    "dust": "dust",
    "day_convection": "day_convection",
    "fire": "fire_temperature",
    "night_microphysics": "night_microphysics",
    "cloud_phase": "cloud_phase",
    "sandwich": "sandwich"
}

# ============================================================================
# CORE PROCESSING FUNCTIONS
# ============================================================================

def get_platform_from_path(band_dir):
    """Determine platform from directory path"""
    band_dir_str = str(band_dir)
    
    if 'himawari9' in band_dir_str.lower():
        return 'Himawari-9', 'ahi'
    elif 'himawari8' in band_dir_str.lower():
        return 'Himawari-8', 'ahi'
    elif 'goes18' in band_dir_str.lower():
        return 'GOES-18', 'abi'
    elif 'goes17' in band_dir_str.lower():
        return 'GOES-17', 'abi'
    elif 'goes16' in band_dir_str.lower():
        return 'GOES-16', 'abi'
    else:
        # Default to Himawari-8 if we can't determine
        return 'Himawari-8', 'ahi'

def get_target_shape(product_info):
    """Determine target resolution based on whether B02 is used"""
    # If B02 is in the bands, use 2200x2200 (1km), otherwise 1100x1100 (2km)
    if "B02" in product_info["bands"]:
        return (2200, 2200)
    else:
        return (1100, 1100)

def linear_scale_with_gamma(data, min_val, max_val, gamma=1.0):
    """
    Apply the core calculation: Byte Value = 255 * ((Data - MIN) / (MAX - MIN))^(1/γ)
    """
    if max_val <= min_val:
        raise ValueError(f"MAX ({max_val}) must be greater than MIN ({min_val})")
    
    data_clipped = np.clip(data, min_val, max_val)
    scaled = (data_clipped - min_val) / (max_val - min_val)
    
    if gamma != 1.0:
        scaled = np.power(scaled, 1.0 / gamma)
    
    byte_value = (scaled * 255).astype(np.uint8)
    return byte_value

def read_band_data(band_file, nodata_value=None, target_shape=None):
    """Read band data from GeoTIFF, optionally resizing to target shape"""
    with rasterio.open(band_file) as src:
        meta = src.meta.copy()
        
        if target_shape and (src.height != target_shape[0] or src.width != target_shape[1]):
            data = src.read(
                1,
                out_shape=target_shape,
                resampling=Resampling.bilinear
            )
            meta.update({
                'height': target_shape[0],
                'width': target_shape[1],
                'transform': src.transform * src.transform.scale(
                    (src.width / target_shape[1]),
                    (src.height / target_shape[0])
                )
            })
        else:
            data = src.read(1)
        
        if nodata_value is None and src.nodata is not None:
            nodata_value = src.nodata
        
        if nodata_value is not None:
            data = data.astype(np.float32)
            data[data == nodata_value] = np.nan
        
        return data, meta

def band_difference(band1_data, band2_data):
    """Calculate band difference with NaN handling"""
    if band1_data.shape != band2_data.shape:
        min_height = min(band1_data.shape[0], band2_data.shape[0])
        min_width = min(band1_data.shape[1], band2_data.shape[1])
        band1_data = band1_data[:min_height, :min_width]
        band2_data = band2_data[:min_height, :min_width]
    
    if band1_data.dtype != np.float32:
        band1_data = band1_data.astype(np.float32)
    if band2_data.dtype != np.float32:
        band2_data = band2_data.astype(np.float32)
    
    diff = band1_data - band2_data
    nan_mask = np.isnan(band1_data) | np.isnan(band2_data)
    diff = np.where(nan_mask, 0, diff)
    
    return diff

def create_area_definition_from_geotiff(meta, platform, sensor):
    """Create a simple AreaDefinition from GeoTIFF metadata"""
    try:
        from pyresample.geometry import AreaDefinition
        
        # Get projection from GeoTIFF
        crs = meta.get('crs')
        if crs is None:
            # Default geostationary projection for Himawari/GOES
            if 'himawari' in platform.lower() or 'ahi' in sensor.lower():
                # Himawari AHI full disk area (approximate)
                proj_dict = {
                    'proj': 'geos',
                    'lon_0': 140.7,
                    'h': 35785863,
                    'x_0': 0,
                    'y_0': 0,
                    'units': 'm'
                }
            else:
                # GOES ABI full disk area (approximate)
                proj_dict = {
                    'proj': 'geos',
                    'lon_0': -75.0,
                    'h': 35786023,
                    'x_0': 0,
                    'y_0': 0,
                    'units': 'm'
                }
        else:
            # Try to extract projection from CRS
            try:
                proj_dict = crs.to_proj4()
                if isinstance(proj_dict, str):
                    # Parse proj4 string to dict
                    import re
                    proj_dict = dict(re.findall(r'\+(\w+)=([\w\.\-]+)', proj_dict))
            except:
                # Fallback to default
                proj_dict = {
                    'proj': 'geos',
                    'lon_0': 140.7,
                    'h': 35785863,
                    'x_0': 0,
                    'y_0': 0,
                    'units': 'm'
                }
        
        # Create area definition
        transform = meta['transform']
        width = meta['width']
        height = meta['height']
        
        # Calculate extent from transform
        left = transform[2]
        top = transform[5]
        right = left + transform[0] * width
        bottom = top + transform[4] * height
        
        area_extent = (left, bottom, right, top)
        
        area_def = AreaDefinition(
            area_id=f'{platform}_{sensor}_full_disk',
            description=f'Full disk area for {platform} {sensor}',
            proj_id='full_disk',
            projection=proj_dict,
            width=width,
            height=height,
            area_extent=area_extent
        )
        
        return area_def
        
    except Exception as e:
        print(f"[!] Warning: Could not create area definition: {e}")
        return None

def create_rgb_with_satpy(product_key, product_info, band_dir, target_shape):
    """Create RGB product using Satpy with proper metadata"""
    if not SATPY_AVAILABLE:
        print(f"[!] Satpy not available for {product_key}, falling back to custom")
        return create_rgb_custom(product_key, product_info, band_dir, target_shape)
    
    try:
        print(f"[SATPY] Creating {product_info['name']} with Satpy...")
        
        # Get platform and sensor from directory path
        platform, sensor = get_platform_from_path(band_dir)
        print(f"[SATPY] Platform: {platform}, Sensor: {sensor}")
        
        # Create a Satpy Scene
        scn = Scene()
        
        # Read all required bands and create DataArrays
        for band_name in product_info["bands"]:
            band_file = band_dir / f"{band_name}.tif"
            if not band_file.exists():
                print(f"[!] Missing band for Satpy: {band_file}")
                return False
            
            # Read band data
            data, meta = read_band_data(band_file, target_shape=target_shape)
            
            # Create area definition
            area_def = create_area_definition_from_geotiff(meta, platform, sensor)
            
            # Determine calibration type
            if band_name in ["B01", "B02", "B03", "B04", "B05"]:
                calibration = "reflectance"
                units = "1"
                standard_name = "toa_reflectance"
            else:
                calibration = "brightness_temperature"
                units = "K"
                standard_name = "toa_brightness_temperature"
            
            # Convert to xarray DataArray
            da = xr.DataArray(
                data,
                dims=['y', 'x'],
                coords={
                    'y': np.arange(data.shape[0]),
                    'x': np.arange(data.shape[1])
                },
                attrs={
                    'name': band_name,
                    'wavelength': BAND_WAVELENGTHS[band_name],
                    'wavelength_units': 'µm',
                    'units': units,
                    'calibration': calibration,
                    'standard_name': standard_name,
                    'platform_name': platform,
                    'sensor': sensor,
                    'resolution': 1000 if band_name == "B02" else 2000,  # B02 is 1km, others 2km
                    'modifiers': [],
                    'area': area_def,
                    'start_time': datetime.now(),
                    'end_time': datetime.now()
                }
            )
            
            # Add to scene with wavelength as key
            wavelength = BAND_WAVELENGTHS[band_name]
            scn[wavelength] = da
        
        # Get Satpy composite name
        satpy_name = SATPY_COMPOSITE_MAP.get(product_key, product_key)
        
        # Generate the composite
        try:
            print(f"[SATPY] Loading composite: {satpy_name}")
            scn.load([satpy_name])
            composite = scn[satpy_name]
        except (KeyError, ValueError) as e:
            print(f"[SATPY] Composite {satpy_name} not found or error: {e}")
            print(f"[SATPY] Trying to create generic composite...")
            
            # Create generic composite from first 3 bands
            if len(product_info["bands"]) >= 3:
                # Get the first 3 bands for RGB
                rgb_bands = product_info["bands"][:3]
                rgb_data = []
                
                for band_name in rgb_bands:
                    wavelength = BAND_WAVELENGTHS[band_name]
                    rgb_data.append(scn[wavelength])
                
                # Create composite
                compositor = GenericCompositor(satpy_name)
                composite = compositor(rgb_data)
            else:
                print(f"[SATPY] Not enough bands for RGB, falling back to custom")
                return create_rgb_custom(product_key, product_info, band_dir, target_shape)
        
        # Convert composite to numpy array
        print(f"[SATPY] Composite shape: {composite.shape}")
        
        if hasattr(composite, 'compute'):
            composite_data = composite.compute().values
        else:
            composite_data = composite.values
        
        # Handle different array shapes
        if composite_data.ndim == 2:
            # Single band, convert to 3-band
            composite_data = np.stack([composite_data, composite_data, composite_data], axis=0)
        elif composite_data.ndim == 3:
            # Already 3-band, ensure correct order
            if composite_data.shape[0] == 3:
                # RGB order (bands, height, width)
                pass
            elif composite_data.shape[2] == 3:
                # Move channels to first dimension (height, width, bands) -> (bands, height, width)
                composite_data = np.transpose(composite_data, (2, 0, 1))
        
        # Ensure uint8 (Satpy composites are usually 0-1 floats)
        if composite_data.dtype != np.uint8:
            if composite_data.max() <= 1.0 and composite_data.min() >= 0.0:
                # Scale 0-1 float to 0-255 uint8
                composite_data = (composite_data * 255).astype(np.uint8)
            else:
                # Normalize to 0-255
                composite_min = np.nanmin(composite_data)
                composite_max = np.nanmax(composite_data)
                if composite_max > composite_min:
                    composite_data = ((composite_data - composite_min) / 
                                     (composite_max - composite_min) * 255).astype(np.uint8)
                else:
                    composite_data = composite_data.astype(np.uint8)
        
        # Create output directory
        sat_dir = band_dir / "sat"
        sat_dir.mkdir(exist_ok=True)
        output_file = sat_dir / f"{product_key}.tif"
        
        # Update metadata
        meta.update({
            'count': 3,
            'dtype': 'uint8',
            'nodata': 0,
            'height': composite_data.shape[1],
            'width': composite_data.shape[2]
        })
        
        # Write output
        with rasterio.open(output_file, 'w', **meta) as dst:
            dst.write(composite_data)
        
        print(f"[SATPY OK] Created: {output_file} ({composite_data.nbytes/1024/1024:.1f} MB)")
        return True
        
    except Exception as e:
        print(f"[SATPY ERROR] Failed to create {product_key} with Satpy: {e}")
        import traceback
        traceback.print_exc()
        print(f"[SATPY] Falling back to custom implementation for {product_key}")
        return create_rgb_custom(product_key, product_info, band_dir, target_shape)

def create_rgb_custom(product_key, product_info, band_dir, target_shape):
    """Original custom implementation for RGB products"""
    if not RASTERIO_AVAILABLE:
        return False
    
    product_name = product_info["name"]
    
    # Create output directory
    sat_dir = band_dir / "sat"
    sat_dir.mkdir(exist_ok=True)
    
    output_file = sat_dir / f"{product_key}.tif"
    
    # Skip if exists
    if output_file.exists() and output_file.stat().st_size > 1000:
        print(f"[~] Already exists: {output_file}")
        return True
    
    try:
        print(f"[CUSTOM] Creating {product_name}...")
        
        # Special handling for sandwich product
        if product_key == "sandwich":
            return create_sandwich_product_enhanced(band_dir, target_shape)
        
        # For regular RGB products
        channels = product_info["channels"]
        formula = product_info["formula"]
        
        band_cache = {}
        all_bands = []
        
        # Collect all unique bands needed
        for channel in channels:
            channel_spec = formula[channel]
            if "operation" in channel_spec and channel_spec["operation"] == "diff":
                all_bands.extend(channel_spec["bands"])
            else:
                all_bands.append(channel_spec["band"])
        
        unique_bands = list(set(all_bands))
        
        # Read all required bands
        for band_name in unique_bands:
            band_file = band_dir / f"{band_name}.tif"
            if not band_file.exists():
                print(f"[!] Missing {band_file}")
                return False
            band_data, meta = read_band_data(band_file, target_shape=target_shape)
            band_cache[band_name] = band_data
        
        # Get common shape
        common_shape = None
        for band_name in unique_bands:
            if common_shape is None:
                common_shape = band_cache[band_name].shape
            else:
                h, w = band_cache[band_name].shape
                common_shape = (min(common_shape[0], h), min(common_shape[1], w))
        
        # Process each channel
        channel_data = {}
        for channel in channels:
            channel_spec = formula[channel]
            
            if "operation" in channel_spec and channel_spec["operation"] == "diff":
                # Band difference
                band1_name, band2_name = channel_spec["bands"]
                band1_data = band_cache[band1_name][:common_shape[0], :common_shape[1]]
                band2_data = band_cache[band2_name][:common_shape[0], :common_shape[1]]
                
                # Calculate difference
                diff = band_difference(band1_data, band2_data)
                
                channel_data[channel] = linear_scale_with_gamma(
                    diff, channel_spec["min"], channel_spec["max"], channel_spec.get("gamma", 1.0)
                )
            else:
                # Single band
                band_name = channel_spec["band"]
                band_data = band_cache[band_name][:common_shape[0], :common_shape[1]]
                
                channel_data[channel] = linear_scale_with_gamma(
                    band_data, channel_spec["min"], channel_spec["max"], channel_spec.get("gamma", 1.0)
                )
        
        # Ensure all channels have same shape
        final_shape = None
        for channel in channels:
            if channel in channel_data:
                if final_shape is None:
                    final_shape = channel_data[channel].shape
                else:
                    h, w = channel_data[channel].shape
                    final_shape = (min(final_shape[0], h), min(final_shape[1], w))
        
        # Crop all channels
        for channel in channels:
            if channel in channel_data:
                channel_data[channel] = channel_data[channel][:final_shape[0], :final_shape[1]]
        
        # Create RGB stack
        rgb_data = np.stack([
            channel_data["R"],
            channel_data["G"],
            channel_data["B"]
        ], axis=0)
        
        # Update metadata
        meta.update({
            'count': 3,
            'dtype': 'uint8',
            'nodata': 0,
            'height': final_shape[0],
            'width': final_shape[1]
        })
        
        # Write output
        with rasterio.open(output_file, 'w', **meta) as dst:
            dst.write(rgb_data)
        
        print(f"[CUSTOM OK] Created: {output_file} ({rgb_data.nbytes/1024/1024:.1f} MB)")
        return True
        
    except Exception as e:
        print(f"[CUSTOM ERROR] Failed to create {product_name}: {e}")
        import traceback
        traceback.print_exc()
        return False

def create_sandwich_product_enhanced(band_dir, target_shape):
    """Create enhanced sandwich product with proper blending"""
    if not RASTERIO_AVAILABLE:
        return False
    
    sat_dir = band_dir / "sat"
    sat_dir.mkdir(exist_ok=True)
    
    output_file = sat_dir / "sandwich.tif"
    
    # Skip if exists
    if output_file.exists() and output_file.stat().st_size > 1000:
        print(f"[~] Already exists: {output_file}")
        return True
    
    # Read IR band (B13)
    b13_file = band_dir / "B13.tif"
    if not b13_file.exists():
        print(f"[!] Missing B13.tif")
        return False
    
    # Read visible band (B02)
    b02_file = band_dir / "B02.tif"
    if not b02_file.exists():
        print(f"[!] Missing B02.tif")
        return False
    
    try:
        print(f"[+] Creating enhanced Sandwich RGB...")
        
        # Read data with consistent shape
        ir_data, meta = read_band_data(b13_file, target_shape=target_shape)
        vis_data, _ = read_band_data(b02_file, target_shape=target_shape)
        
        # Ensure same shape
        min_height = min(ir_data.shape[0], vis_data.shape[0])
        min_width = min(ir_data.shape[1], vis_data.shape[1])
        ir_data = ir_data[:min_height, :min_width]
        vis_data = vis_data[:min_height, :min_width]
        
        # Replace NaN with mean values
        if np.any(np.isnan(ir_data)):
            ir_mean = np.nanmean(ir_data)
            ir_data = np.where(np.isnan(ir_data), ir_mean, ir_data)
        
        if np.any(np.isnan(vis_data)):
            vis_mean = np.nanmean(vis_data)
            vis_data = np.where(np.isnan(vis_data), vis_mean, vis_data)
        
        # Process IR band
        ir_norm = linear_scale_with_gamma(ir_data, 203.0, 323.0, gamma=1.0)
        ir_inverted = 255 - ir_norm
        
        # Apply color mapping
        r_channel = ir_inverted
        g_channel = (ir_inverted * 0.7).astype(np.uint8)
        b_channel = np.zeros_like(ir_inverted, dtype=np.uint8)
        
        # Process visible band for luminance
        vis_norm = linear_scale_with_gamma(vis_data, 0.0, 100.0, gamma=1.0)
        
        # Blend using luminance overlay
        r_float = r_channel.astype(np.float32) / 255.0
        g_float = g_channel.astype(np.float32) / 255.0
        b_float = b_channel.astype(np.float32) / 255.0
        vis_float = vis_norm.astype(np.float32) / 255.0
        
        alpha = 0.6
        r_blended = (r_float * alpha) + (vis_float * (1 - alpha))
        g_blended = (g_float * alpha) + (vis_float * (1 - alpha))
        b_blended = (b_float * alpha) + (vis_float * (1 - alpha))
        
        r_final = (r_blended * 255).astype(np.uint8)
        g_final = (g_blended * 255).astype(np.uint8)
        b_final = (b_blended * 255).astype(np.uint8)
        
        # Stack RGB channels
        rgb_data = np.stack([r_final, g_final, b_final], axis=0)
        
        # Update metadata
        meta.update({
            'count': 3,
            'dtype': 'uint8',
            'nodata': 0,
            'height': min_height,
            'width': min_width
        })
        
        # Write output
        with rasterio.open(output_file, 'w', **meta) as dst:
            dst.write(rgb_data)
        
        print(f"[OK] Created enhanced sandwich: {output_file} ({rgb_data.nbytes/1024/1024:.1f} MB)")
        return True
        
    except Exception as e:
        print(f"[!] Failed to create sandwich: {e}")
        import traceback
        traceback.print_exc()
        return False

def create_rgb_product(product_key, product_info, band_dir):
    """Main function to create RGB product - uses Satpy or custom based on config"""
    # Get target shape based on whether B02 is used
    target_shape = get_target_shape(product_info)
    print(f"[+] Target resolution: {target_shape[0]}x{target_shape[1]} ({'1km' if target_shape[0]==2200 else '2km'})")
    
    # Check if we should use Satpy for this product
    if product_info.get("use_satpy", False) and SATPY_AVAILABLE:
        return create_rgb_with_satpy(product_key, product_info, band_dir, target_shape)
    else:
        return create_rgb_custom(product_key, product_info, band_dir, target_shape)


def save_product_metadata(output_file, product_info, channel_data=None):
    """Save product metadata as JSON"""
    try:
        meta_file = output_file.with_suffix('.json')
        
        metadata = {
            "product_name": product_info["name"],
            "description": product_info.get("description", ""),
            "creation_date": datetime.now().isoformat(),
            "channels": {},
            "statistics": {}
        }
        
        # Add channel info if provided
        if channel_data:
            for channel in ["R", "G", "B"]:
                if channel in channel_data:
                    data = channel_data[channel]
                    valid_data = data[~np.isnan(data)] if data.dtype == np.float32 else data
                    if len(valid_data) > 0:
                        metadata["statistics"][channel] = {
                            "min": float(np.min(valid_data)),
                            "max": float(np.max(valid_data)),
                            "mean": float(np.mean(valid_data)),
                            "std": float(np.std(valid_data))
                        }
        
        # Save to file
        with open(meta_file, 'w') as f:
            json.dump(metadata, f, indent=2)
    except Exception as e:
        print(f"[!] Could not save metadata: {e}")

def find_band_files(base_dir):
    """Find ALL band files in ANY structure"""
    print(f"[+] Searching for band files in: {base_dir}")
    
    band_patterns = [
        # Himawari9 structure
        f"{base_dir}/himawari9/AHI-L1b-FLDK_*/B??.tif",
        # Himawari8 structure
        f"{base_dir}/himawari8/AHI-L1b-FLDK_*/B??.tif",
        # Sat structure  
        f"{base_dir}/Sat/*/*/*/*/B??.tif",
        f"{base_dir}/Sat/*/*/*/B??.tif",
        f"{base_dir}/Sat/*/*/B??.tif",
        f"{base_dir}/Sat/*/B??.tif",
        # Any other structure
        f"{base_dir}/**/B??.tif",
    ]
    
    band_files = []
    for pattern in band_patterns:
        files = glob.glob(pattern, recursive=True)
        band_files.extend(files)
    
    # Group by directory and remove duplicates
    band_groups = {}
    for file_path in band_files:
        dir_path = os.path.dirname(file_path)
        if dir_path not in band_groups:
            band_groups[dir_path] = []
        band_name = os.path.basename(file_path)
        if band_name not in band_groups[dir_path]:
            band_groups[dir_path].append(band_name)
    
    # Filter directories that have at least B01, B02, B03
    valid_dirs = []
    for dir_path, files in band_groups.items():
        has_basic = all(f"{band}.tif" in files for band in ["B01", "B02", "B03"])
        if has_basic:
            valid_dirs.append(Path(dir_path))
    
    # Remove duplicates
    valid_dirs = list(set(valid_dirs))
    
    print(f"[+] Found {len(valid_dirs)} valid directories with band files")
    for d in valid_dirs:
        print(f"    - {d}")
    
    return valid_dirs

def print_product_summary():
    """Print summary of all available products"""
    print("\n" + "="*80)
    print("AVAILABLE RGB PRODUCTS - SCIENTIFIC STANDARDS")
    print("="*80)
    
    for key, info in PRODUCTS.items():
        print(f"\n{key.upper()}: {info['name']}")
        print(f"  Purpose: {info['description']}")
        print(f"  Bands required: {', '.join(info['bands'])}")
        print(f"  Uses Satpy: {info.get('use_satpy', False)}")
        
        if 'formula' in info:
            print("  Channel composition:")
            for channel in info['channels']:
                spec = info['formula'][channel]
                if 'operation' in spec and spec['operation'] == 'diff':
                    print(f"    {channel}: {spec['bands'][0]} - {spec['bands'][1]} "
                          f"(MIN={spec['min']}, MAX={spec['max']}, γ={spec.get('gamma', 1.0)})")
                else:
                    print(f"    {channel}: {spec['band']} "
                          f"(MIN={spec['min']}, MAX={spec['max']}, γ={spec.get('gamma', 1.0)})")
    
    print("\n" + "="*80)
    print("KEY BAND INFORMATION:")
    for band, wavelength in BAND_WAVELENGTHS.items():
        print(f"  {band}: {wavelength} µm")
    print("="*80)

def main():
    import argparse
    
    parser = argparse.ArgumentParser(
        description="Himawari Advanced RGB Generator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python himawari_rgb.py -i D:/Codework/MonWatch-UI-main-V2/Public/Download
  python himawari_rgb.py -i . --products natural,airmass,dust
  python himawari_rgb.py -i . --list-products
  python himawari_rgb.py -i . --all
        """
    )
    
    parser.add_argument("-i", "--input", required=True,
                       help="Base directory (like Public/Download)")
    parser.add_argument("--products", default="natural",
                       help="Comma-separated products (default: natural)")
    parser.add_argument("--all", action="store_true",
                       help="Create all available products")
    parser.add_argument("--list-products", action="store_true",
                       help="List all available products and exit")
    parser.add_argument("--force-custom", action="store_true",
                       help="Force use of custom implementation even if Satpy is available")
    
    args = parser.parse_args()
    
    if args.list_products:
        print_product_summary()
        sys.exit(0)
    
    if not RASTERIO_AVAILABLE:
        print("[!] ERROR: rasterio is required. Install with: pip install rasterio")
        sys.exit(1)
    
    # If force custom, disable Satpy for all products
    if args.force_custom:
        print("[!] Forcing custom implementation for all products")
        for product_key in PRODUCTS:
            PRODUCTS[product_key]["use_satpy"] = False
    
    base_dir = Path(args.input)
    
    if not base_dir.exists():
        print(f"[!] Directory doesn't exist: {base_dir}")
        sys.exit(1)
    
    print("\n" + "="*80)
    print("HIMAWARI RGB GENERATOR")
    print("="*80)
    print(f"Input: {base_dir}")
    print(f"Satpy available: {SATPY_AVAILABLE}")
    print("="*80)
    
    # Parse products
    if args.all:
        products_to_create = list(PRODUCTS.keys())
    else:
        products_to_create = [p.strip().lower() for p in args.products.split(',')]
        valid = [p for p in products_to_create if p in PRODUCTS]
        invalid = [p for p in products_to_create if p not in PRODUCTS]
        if invalid:
            print(f"[!] Invalid products: {invalid}")
            print(f"[!] Valid products: {', '.join(PRODUCTS.keys())}")
            products_to_create = valid
    
    print(f"\nProducts to create: {', '.join(products_to_create)}")
    
    # Find band directories
    band_dirs = find_band_files(base_dir)
    
    if not band_dirs:
        print("[!] NO BAND FILES FOUND!")
        sys.exit(1)
    
    # Process each directory
    total_created = 0
    total_dirs = len(band_dirs)
    
    for i, band_dir in enumerate(band_dirs):
        print(f"\n[{i+1}/{total_dirs}] Processing: {band_dir}")
        
        available_files = [f.stem for f in band_dir.glob("B??.tif")]
        
        for product_key in products_to_create:
            product_info = PRODUCTS[product_key]
            required_bands = product_info["bands"]
            
            # Check if all required bands exist
            has_all_bands = all(f"{band}.tif" in [f"{b}.tif" for b in available_files] 
                              for band in required_bands)
            
            if not has_all_bands:
                missing = [band for band in required_bands 
                          if f"{band}.tif" not in [f"{b}.tif" for b in available_files]]
                print(f"  [!] Skipping {product_key}: missing bands {missing}")
                continue
            
            # Create the product
            success = create_rgb_product(product_key, product_info, band_dir)
            if success:
                total_created += 1
    
    print("\n" + "="*80)
    print("PROCESSING COMPLETE")
    print("="*80)
    print(f"Directories processed: {total_dirs}")
    print(f"Products created: {total_created}")
    
    # Show what was made
    print("\n[+] Generated products:")
    for band_dir in band_dirs:
        sat_dir = band_dir / "sat"
        if sat_dir.exists():
            tifs = list(sat_dir.glob("*.tif"))
            if tifs:
                print(f"\n{sat_dir}:")
                for tif in tifs:
                    size_mb = tif.stat().st_size / (1024*1024)
                    print(f"  ✓ {tif.name} ({size_mb:.1f} MB)")

if __name__ == "__main__":
    main()