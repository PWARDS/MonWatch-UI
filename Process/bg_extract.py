#!/usr/bin/env python3
"""
Himawari AHI Satellite Data Processor - EXTRACTION ONLY
Extracts all .bz2 files and deletes originals
"""

import sys
import os
import bz2
from pathlib import Path
from typing import Tuple

def extract_bz2_files(input_dir: Path) -> Tuple[int, int]:
    """
    Extract all .bz2 files and delete originals
    Returns: (success_count, total_count)
    """
    print("[+] Extracting .bz2 files...")
    
    # Find all .bz2 files recursively
    bz2_files = list(input_dir.rglob("*.bz2"))
    
    if not bz2_files:
        print("[!] No .bz2 files found")
        return 0, 0
    
    print(f"[+] Found {len(bz2_files)} .bz2 files to extract")
    
    success_count = 0
    for bz2_file in bz2_files:
        try:
            filename = bz2_file.name
            dat_path = bz2_file.with_suffix('')
            
            # Skip if already extracted
            if dat_path.exists():
                print(f"[~] Already extracted: {filename}")
                bz2_file.unlink()  # Delete original
                success_count += 1
                continue
            
            print(f"[+] Extracting: {filename}")
            
            # Extract file
            with bz2.open(bz2_file, 'rb') as f_in:
                data = f_in.read()
            
            with open(dat_path, 'wb') as f_out:
                f_out.write(data)
            
            # Delete original
            bz2_file.unlink()
            success_count += 1
            
            print(f"[OK] Extracted and deleted: {filename}")
            
        except Exception as e:
            print(f"[!] Failed to extract {bz2_file.name}: {str(e)}")
    
    print(f"[OK] Extraction complete: {success_count}/{len(bz2_files)} files")
    return success_count, len(bz2_files)

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Extract Himawari AHI .bz2 files")
    parser.add_argument("-i", "--input", required=True, help="Input directory containing .bz2 files")
    parser.add_argument("--keep", action="store_true", help="Keep original .bz2 files (don't delete)")
    
    args = parser.parse_args()
    
    input_dir = Path(args.input)
    
    if not input_dir.exists():
        print(f"[!] Input directory does not exist: {input_dir}")
        sys.exit(1)
    
    print("\n" + "="*60)
    print("HIMAWARI AHI DATA EXTRACTOR")
    print("="*60)
    print(f"Input directory: {input_dir}")
    print("="*60)
    
    success, total = extract_bz2_files(input_dir)
    
    print("\n" + "="*60)
    print("EXTRACTION SUMMARY")
    print("="*60)
    print(f"Successfully extracted: {success}/{total} files")
    
    # Output for GUI/script chaining
    print("\nSTATISTICS_OUTPUT:")
    print(f"Extracted: {success}")
    print(f"Total to extract: {total}")

if __name__ == "__main__":
    main()